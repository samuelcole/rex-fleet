# SPDX-License-Identifier: Apache-2.0
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import fleet
import scheduler as q


class Dispatch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "fixture.sqlite3"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            fleet.schema
            + q.SCHEMA
            + """
          INSERT INTO workers VALUES('coordinator','pi_main',NULL,'m');
          INSERT INTO workers VALUES('build','pi_a','pi_main','a');
          INSERT INTO workers VALUES('review','pi_b','pi_main','b');
          INSERT INTO workers VALUES('other','pi_c','pi_main','c');
        """
        )
        self.addCleanup(patch.stopall)
        patch.object(fleet, "db", self.db, create=True).start()
        patch.object(fleet, "me", "pi_main", create=True).start()
        self.live = {
            sid: {"model": p + "/model", "idle": True}
            for sid, p in [
                ("pi_main", "one"),
                ("pi_a", "one"),
                ("pi_b", "one"),
                ("pi_c", "two"),
            ]
        }
        self.call = patch.object(
            fleet, "pi_call", side_effect=lambda sid, _, **kwargs: self.live[sid]
        ).start()
        self.notice = patch.object(fleet, "notify").start()
        self.output = patch("builtins.print").start()
        self.epoch = q.epoch()

    def limit(self, count, provider="one"):
        q.command(SimpleNamespace(action="limit", provider=provider, count=count))

    def add(self, name="build", deps=None, priority=0, start=0):
        q.enqueue(name, "Check fixtures only", deps or [], priority, start)

    def step(self):
        q.step(self.epoch, True)
        return [
            r[0] for r in self.db.execute("SELECT recipient FROM messages ORDER BY id")
        ]

    def read(self):
        with self.db:
            self.db.execute("UPDATE messages SET opened='read'")

    def native(self):
        with self.db:
            self.db.execute("UPDATE workers SET sid='claude_native' WHERE name='other'")
        self.live["pi_a"]["model"] = "claude-code/opus"
        return patch.object(
            fleet,
            "native_status",
            create=True,
            return_value={"idle": True, "model": "claude-code/opus"},
        ).start()

    def test_native_shares_provider_and_withdraws_via_hook(self):
        self.native()
        self.limit(1, "claude-code")
        self.add("other")
        self.add("build")
        self.live["pi_a"]["idle"] = False
        self.assertFalse(self.step())
        self.live["pi_a"]["idle"] = True
        self.assertEqual(self.step(), ["claude_native"])
        with self.assertRaisesRegex(SystemExit, "reservation"):
            fleet.manage("close", "other")
        with (
            patch.object(fleet, "state", self.path.parent, create=True),
            patch("claude_bridge.forget") as forget,
        ):
            q.change(1, "cancel", "withdraw native notice")
            forget.assert_called_once_with(self.path.parent, "claude_native", 1)
        self.assertEqual(self.step(), ["claude_native", "pi_a"])

    def test_native_without_any_model_counts_but_cannot_receive_job(self):
        status = self.native()
        status.return_value = {"idle": False, "model": None}
        self.limit(1, "claude-code")
        with self.assertRaisesRegex(ValueError, "current model"):
            self.add("other")
        self.add("build")
        self.assertFalse(self.step())
        status.return_value["idle"] = True
        self.assertEqual(self.step(), ["pi_a"])

    def configured_native(self):
        status = self.native()
        status.return_value = {"idle": True, "model": None}
        with self.db:
            self.db.execute(
                "INSERT INTO claude_sessions VALUES('claude_native','/fixture','opus')"
            )
        self.limit(1, "claude-code")
        return status

    def test_configured_native_flagged_at_reservation_and_read(self):
        self.configured_native()
        self.add("other")
        self.add("build")
        self.assertIn("unverified", q.tasks()[1]["model"])
        self.live["pi_a"]["idle"] = False
        self.assertFalse(self.step())
        self.live["pi_a"]["idle"] = True
        self.assertEqual(self.step(), ["claude_native"])
        with (
            patch.object(fleet, "me", "claude_native"),
            patch("claude_bridge.forget"),
            patch.object(fleet, "state", self.path.parent, create=True),
        ):
            fleet.read(1)
        self.assertIn("unverified", str(self.output.call_args))
        self.assertEqual(self.step(), ["claude_native"])

    def test_configured_native_never_overrides_probe_or_drift(self):
        status = self.configured_native()
        self.add("other")
        status.side_effect = ValueError("wrong process")
        with self.assertRaises(ValueError):
            self.step()
        status.side_effect = None
        status.return_value["model"] = "claude-code/sonnet"
        self.assertFalse(self.step())
        status.return_value["model"] = None
        self.assertFalse(self.step())
        self.assertEqual(q.tasks()[1]["state"], "reconcile")
        with self.assertRaises(ValueError):
            q.change(1, "resume", "model missing again")
        q.change(1, "cancel", "inspected session")
        self.add("other")
        self.assertEqual(self.step(), ["claude_native"])
        with self.db:
            self.db.execute("UPDATE claude_sessions SET model='sonnet'")
        with (
            patch.object(fleet, "me", "claude_native"),
            self.assertRaisesRegex(SystemExit, "Scheduled assignment"),
        ):
            fleet.read(1)

    def test_pending_shift_cancellation_cannot_erase_drift(self):
        status = self.configured_native()
        self.add("other")

        def during_probe(sid):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute(
                    "INSERT INTO shifts(successor,predecessor,block,handoff) VALUES('pi_next','pi_main','n','{}')"
                )
            return {"idle": True, "model": "claude-code/sonnet"}

        status.side_effect = during_probe
        with self.assertRaisesRegex(SystemExit, "Shift pending"):
            self.step()
        with self.db:
            self.db.execute("DELETE FROM shifts WHERE started IS NULL")
        status.side_effect = None
        self.assertFalse(self.step())
        self.assertEqual(q.tasks()[1]["state"], "reconcile")

    def test_add_during_earlier_probe_is_covered_by_later_observation(self):
        status = self.configured_native()

        def during_probe(sid, action):
            if sid == "pi_a":
                with (
                    closing(sqlite3.connect(self.path)) as db,
                    patch.object(fleet, "db", db),
                ):
                    db.row_factory = sqlite3.Row
                    self.add("other")
                status.return_value["model"] = "claude-code/sonnet"
            return self.live[sid]

        self.call.side_effect = during_probe
        self.assertFalse(self.step())
        self.call.side_effect = lambda sid, action: self.live[sid]
        status.return_value["model"] = None
        self.assertFalse(self.step())
        self.assertEqual(q.tasks()[1]["state"], "reconcile")

    def test_old_observation_cannot_invalidate_a_new_approval(self):
        self.limit(2)
        self.add("build")

        def probe(sid, action):
            observed = self.live[sid].copy()
            if sid == "pi_a":
                self.live[sid]["model"] = "one/new"
                self.call.side_effect = lambda target, _: self.live[target]
                with (
                    closing(sqlite3.connect(self.path)) as db,
                    patch.object(fleet, "db", db),
                ):
                    db.row_factory = sqlite3.Row
                    q.change(1, "cancel", "replacing model")
                    self.add("build")
            return observed

        self.call.side_effect = probe
        self.assertFalse(self.step())
        self.assertEqual(q.tasks()[2]["state"], "ready")
        self.assertEqual(self.step(), ["pi_a"])

    def test_default_pause_dry_run_and_coordinator_budget(self):
        self.add()
        self.assertEqual(self.step(), [])
        self.limit(1)
        self.assertEqual(self.step(), [])
        self.limit(2)
        q.step(self.epoch, False)
        self.notice.assert_not_called()
        self.assertEqual(self.step(), ["pi_a"])
        self.assertEqual(q.tasks()[1]["mail"], 1)
        self.assertEqual(
            self.db.execute("SELECT mail FROM assignments").fetchone()[0], 1
        )

    def test_long_block_frees_capacity_test_wait_does_not(self):
        self.limit(2)
        self.add()
        self.add("review")
        self.step()
        with self.assertRaises(ValueError):
            q.change(1, "block", "still unread")
        self.read()
        self.assertEqual(self.step(), ["pi_a"])
        q.change(1, "block", "external dependency")
        self.assertEqual(self.step(), ["pi_a", "pi_b"])
        q.change(1, "resume", "dependency resolved; repeat check is safe")
        self.read()
        self.assertEqual(self.step(), ["pi_a", "pi_b"])
        q.change(2, "done", "verified")
        self.assertEqual(self.step(), ["pi_a", "pi_b", "pi_a"])

    def test_dependency_is_explicit_not_an_idle_status_or_mail(self):
        self.limit(3)
        self.add()
        self.add("review", [1], 100)
        self.step()
        self.read()
        self.assertEqual(self.step(), ["pi_a"])
        q.change(1, "done", "verified result")
        self.assertEqual(self.step(), ["pi_a", "pi_b"])

    def test_cancel_does_not_satisfy_dependency(self):
        self.limit(3)
        self.add()
        self.add("review", [1])
        q.change(1, "cancel", "obsolete")
        self.assertFalse(self.step())
        with self.assertRaises(ValueError):
            self.add("other", [1])
        with self.assertRaises(ValueError):
            self.add("other", [5])

    def test_earliest_priority_provider_and_busy_outside_queue(self):
        self.limit(2)
        self.limit(1, "two")
        self.add("build", start=9999999999)
        self.add("review", priority=9)
        self.add("other")
        self.live["pi_a"]["idle"] = False
        self.assertEqual(self.step(), ["pi_c"])
        self.live["pi_a"]["idle"] = True
        self.assertEqual(self.step(), ["pi_c", "pi_b"])
        self.limit(3)
        self.assertEqual(self.step(), ["pi_c", "pi_b"])

    def test_unread_and_session_drift(self):
        self.limit(3)
        self.add()
        with self.db:
            self.db.execute(
                "INSERT INTO messages(sender,recipient,body) VALUES('pi_b','pi_a','wait')"
            )
        self.step()
        self.read()
        self.live["pi_a"]["model"] = "one/new"
        self.step()
        self.live["pi_a"]["model"] = "one/model"
        with self.db:
            self.db.execute("UPDATE workers SET block='replacement' WHERE name='build'")
        self.step()
        self.notice.assert_not_called()

    def test_crash_after_commit_never_reissues(self):
        self.limit(2)
        self.add()
        self.notice.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.step()
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            with patch.object(fleet, "db", db):
                self.assertEqual(q.tasks()[1]["state"], "running")
                q.step(self.epoch, True)
        self.notice.assert_called_once()

    def test_shift_and_worker_cannot_assign(self):
        self.limit(2)
        self.add()
        with patch.object(fleet, "me", "pi_a"), self.assertRaises(SystemExit):
            self.step()
        with self.db:
            self.db.execute(
                "INSERT INTO shifts(successor,predecessor,block,handoff) VALUES('pi_next','pi_main','n','{}')"
            )
        with self.assertRaises(SystemExit):
            self.step()
        with self.db:
            self.db.execute("UPDATE shifts SET started='a',undone='b'")
        with self.assertRaises(SystemExit):
            self.step()
        self.limit(2)
        q.step(q.epoch(), True)
        self.notice.assert_not_called()

    def test_priority_before_fifo_with_both_eligible(self):
        self.limit(2)
        self.add()
        self.add("review", priority=10)
        self.assertEqual(self.step(), ["pi_b"])

    def test_reservation_prevents_switch_before_notice_and_until_release(self):
        self.limit(2)
        self.add()

        def between_commit_and_notice(*args, **kwargs):
            if args and args[0] == "Reserved":
                with self.assertRaisesRegex(SystemExit, "reservation"):
                    fleet.manage("switch", "build", "two/model")

        self.output.side_effect = between_commit_and_notice
        self.step()
        self.read()
        with self.assertRaisesRegex(SystemExit, "reservation"):
            fleet.manage("switch", "build", "two/model")
        q.change(1, "done", "verified")
        fleet.manage("switch", "build", "two/model")

    def test_worker_cannot_read_brief_on_different_model(self):
        self.limit(2)
        self.add()
        self.step()
        with patch.object(fleet, "me", "pi_a"):
            self.live["pi_a"]["model"] = "two/model"
            with self.assertRaisesRegex(SystemExit, "Scheduled assignment"):
                fleet.read(1)
            self.assertIsNone(
                self.db.execute("SELECT opened FROM messages").fetchone()[0]
            )
            self.live["pi_a"]["model"] = "one/model"
            with self.assertRaisesRegex(SystemExit, "Scheduled assignment"):
                fleet.read(1)

    def test_running_drift_survives_missing_metadata_and_restart(self):
        status = self.configured_native()
        self.add("other")
        self.step()
        status.return_value["model"] = "claude-code/sonnet"
        with self.assertRaises(ValueError):
            self.step()
        status.return_value["model"] = None
        with closing(sqlite3.connect(self.path)) as db, patch.object(fleet, "db", db):
            db.row_factory = sqlite3.Row
            self.assertEqual(q.tasks()[1]["state"], "reconcile")
            with (
                patch.object(fleet, "me", "claude_native"),
                self.assertRaisesRegex(SystemExit, "Scheduled assignment"),
            ):
                fleet.read(1)
            with self.assertRaisesRegex(SystemExit, "reservation"):
                fleet.manage("close", "other")

    def test_pending_shift_allows_existing_read_not_new_dispatch(self):
        self.limit(2)
        self.add()
        self.step()
        with self.db:
            self.db.execute(
                "INSERT INTO shifts(successor,predecessor,block,handoff) VALUES('pi_next','pi_main','n','{}')"
            )
        with self.assertRaises(SystemExit):
            self.step()
        with patch.object(fleet, "me", "pi_a"):
            fleet.read(1)
        self.assertIsNotNone(
            self.db.execute("SELECT opened FROM messages").fetchone()[0]
        )

    def test_cancel_unread_after_model_drift(self):
        self.limit(2)
        self.add()
        self.step()
        self.live["pi_a"]["model"] = "two/model"
        q.change(1, "cancel", "unread stale assignment")
        self.call.assert_any_call("pi_a", "withdraw", mail=1)
        self.assertEqual(
            self.db.execute("SELECT opened FROM messages").fetchone()[0], "withdrawn"
        )
        with (
            patch.object(fleet, "me", "pi_a"),
            self.assertRaisesRegex(SystemExit, "Scheduled assignment"),
        ):
            fleet.read(1)
        self.add("review")
        self.assertEqual(self.step(), ["pi_a", "pi_b"])

    def test_lost_status_and_concurrent_revision(self):
        self.limit(2)
        self.add()
        self.call.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.step()

        def pause(sid, _):
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("UPDATE dispatch_limits SET ceiling=ceiling+1")
            return self.live[sid]

        self.call.side_effect = pause
        self.assertFalse(self.step())

    def test_no_duplicate_ticket_and_no_preclose_receipt_after_assignment(self):
        self.limit(2)
        self.add()
        with self.assertRaises(sqlite3.IntegrityError):
            self.add()
        self.db.executescript(
            "CREATE TABLE IF NOT EXISTS preclosed(sid TEXT PRIMARY KEY,block TEXT); INSERT INTO preclosed VALUES('pi_a','a');"
        )
        self.step()
        self.assertFalse(self.db.execute("SELECT * FROM preclosed").fetchall())
