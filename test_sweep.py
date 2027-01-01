# SPDX-License-Identifier: Apache-2.0
import contextlib
import io
import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fleet
import pulls
import sweep


class SweepTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Its stand-in sessions' notices look like real ones in a live session.
        quiet = contextlib.redirect_stdout(io.StringIO())
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.path = Path(tmp.name) / "active"
        self.path.write_text("job-1 job-2")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            fleet.schema
            + """
            INSERT INTO workers VALUES('coordinator','pi_main',NULL,'a');
            INSERT INTO workers VALUES('job-1','pi_one','pi_main','b');
            INSERT INTO workers VALUES('job-2','pi_two','pi_main','c');
            INSERT INTO messages(sender,recipient,created,opened)
                VALUES('pi_one','pi_main',datetime('now','-11 minutes'),'read');
            INSERT INTO messages(sender,recipient,created)
                VALUES('pi_two','pi_main',datetime('now','-11 minutes'));
        """
        )
        self.patch(fleet, "db", self.db, create=True)
        self.patch(fleet, "me", "pi_main", create=True)
        self.call = self.patch(fleet, "pi_call", return_value={"idle": True})
        self.clock = self.patch(sweep.time, "monotonic", return_value=0)
        self.epoch = sweep.ownership()
        self.previous = {}
        self.base = sweep.time.time()

    def patch(self, *args, **kwargs):
        obj = patch.object(*args, **kwargs)
        self.addCleanup(obj.stop)
        return obj.start()

    def poll(self, tick=0, send=True):
        self.clock.return_value = tick
        self.previous = sweep.poll(self.path, self.epoch, self.previous, send)
        return [
            row[0]
            for row in self.db.execute(
                "SELECT body FROM messages WHERE sender=recipient AND sender='pi_main'"
            )
        ]

    def test_no_mail_reminder_without_direct_mail(self):
        self.db.execute("DELETE FROM messages WHERE id=2")
        self.db.commit()
        [body] = self.poll()
        self.assertIn("job-1 #1", body)
        self.assertNotIn("job-2", body)

    def poll_at(self, tick):
        """Like poll, with the wall clock and new mail's date moving too."""
        last = self.db.execute("SELECT max(id) FROM messages").fetchone()[0]
        with patch.object(sweep.time, "time", return_value=self.base + tick):
            bodies = self.poll(tick)
        with self.db:
            self.db.execute(
                "UPDATE messages SET created=datetime(?,'unixepoch') WHERE id>?",
                (self.base + tick, last),
            )
        return bodies

    def finish(self, **states):
        """Link job-1 to PRs 1, 2... and give each a (state, minutes since merge)."""
        self.path.write_text("")
        self.states = {}
        for key, (state, minutes) in states.items():
            number = int(key[1:])
            when = minutes is not None and sweep.time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", sweep.time.gmtime(self.base - minutes * 60)
            )
            self.states[f"repos/a/b/pulls/{number}"] = [json.dumps([state, when or None])]
            with self.db:
                self.db.execute(
                    "INSERT OR IGNORE INTO pr_work VALUES('a/b',?,'job-1')", (number,)
                )
        return self.patch(
            pulls, "github", side_effect=lambda endpoint, query: self.states[endpoint]
        )

    def test_session_open_after_its_prs_merged_reminds_once_per_merge(self):
        self.finish(p1=("closed", 31), p2=("closed", None))
        [body] = self.poll_at(0)
        self.assertIn("job-1 (merged a/b#1): still open", body)
        self.assertNotIn("job-2", body)
        self.previous = {}  # as after a restart
        self.assertEqual(len(self.poll_at(3600)), 1)
        # Releasing the PRs, which pre-closed needs, changes nothing.
        with patch.object(pulls, "github", return_value=["closed"]):
            pulls.release(fleet, "a/b#1")
            pulls.release(fleet, "a/b#2")
        self.assertEqual(len(self.poll_at(7200)), 1)
        self.finish(p3=("closed", 40), p1=("closed", 99), p2=("closed", None))
        self.assertIn("a/b#3", self.poll_at(10800)[1])

    def test_only_a_merge_earns_another_reminder(self):
        self.finish(p1=("closed", 31))
        self.assertEqual(len(self.poll_at(0)), 1)
        self.finish(p1=("closed", 31), p2=("closed", None))
        self.assertEqual(len(self.poll_at(3600)), 1)
        # Reopened, then merged.
        self.finish(p1=("closed", 31), p2=("closed", 0))
        self.assertIn("(merged a/b#1 a/b#2)", self.poll_at(7200)[1])

    def test_a_github_timeout_is_waited_for_once_a_pass(self):
        github = self.finish(p1=("closed", 31))
        with self.db:
            self.db.execute("INSERT INTO pr_work VALUES('a/b',2,'job-2')")
        self.path.write_text("job-1")
        github.side_effect = subprocess.TimeoutExpired("gh", 60)
        [body] = self.poll()
        self.assertIn("job-1 #1: report", body)
        self.assertEqual(github.call_count, 1)

    def test_released_pr_is_still_known(self):
        self.finish(p1=("closed", 31))
        with patch.object(pulls, "github", return_value=["closed"]):
            pulls.release(fleet, "a/b#1")
        self.assertIn("a/b#1", self.poll()[0])

    def test_no_merge_reminder_while_work_is_open_recent_or_busy(self):
        self.finish(p1=("closed", 31), p2=("open", None))
        self.assertEqual(self.poll(), [])
        self.finish(p2=("closed", None), p1=("closed", 29))
        self.assertEqual(self.poll(), [])
        self.finish(p2=("closed", None), p1=("closed", None))
        self.assertEqual(self.poll(), [])
        self.finish(p2=("closed", None), p1=("closed", 31))
        self.call.return_value = {"idle": False}
        self.assertEqual(self.poll(), [])
        with self.db:
            self.db.execute("UPDATE workers SET block=NULL WHERE name='job-1'")
        self.call.return_value = {"idle": True}
        self.assertEqual(self.poll(), [])

    def test_merge_reminder_is_silent_when_github_or_owner_is_unknown(self):
        github = self.finish(p1=("closed", 31), p2=("closed", 31))
        good = github.side_effect
        for error in (
            subprocess.CalledProcessError(1, "gh"),
            subprocess.TimeoutExpired("gh", 60),
            FileNotFoundError("gh"),
        ):
            github.side_effect = error
            self.assertEqual(self.poll(), [])
        for answer in ([], ["null"], ['["odd",null]'], ["not json"]):
            github.side_effect = lambda endpoint, query, answer=answer: (
                answer if endpoint.endswith("/2") else good(endpoint, query)
            )
            self.assertEqual(self.poll(), [])
        github.side_effect = good
        with self.db:
            self.db.execute("DELETE FROM pr_work")
        github.reset_mock()
        self.assertEqual(self.poll(), [])
        github.assert_not_called()

    def test_merge_reminder_drops_a_pr_list_that_changed_meanwhile(self):
        github = self.finish(p1=("closed", 31))
        good = github.side_effect

        def another(endpoint, query):
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO pr_work VALUES('a/b',9,'job-1')")
            return good(endpoint, query)

        github.side_effect = another
        self.assertEqual(self.poll(), [])

    def test_a_database_from_before_the_update_still_sweeps(self):
        self.finish(p1=("closed", 31))
        self.db.execute("DROP TABLE pr_released")
        self.path.write_text("job-1")
        self.assertIn("job-1 #1", self.poll()[0])

    def test_busy_an_hour_off_the_watchlist_reminds_once_per_stretch(self):
        self.path.write_text("")
        self.call.return_value = {"idle": False}
        self.assertEqual(self.poll_at(0), [])
        # Mail to a hung worker mustn't restart its clock.
        with self.db:
            self.db.execute(
                "INSERT INTO messages(sender,recipient) VALUES('pi_main','pi_one')"
            )
        self.assertEqual(self.poll_at(3599), [])
        [body] = self.poll_at(3600)
        self.assertIn("job-1: busy", body)
        self.assertIn("job-2: busy", body)
        self.assertEqual(len(self.poll_at(7200)), 1)
        self.call.return_value = {"idle": True}
        self.assertEqual(len(self.poll_at(7500)), 1)
        self.call.return_value = {"idle": False}
        self.assertEqual(len(self.poll_at(7800)), 1)
        self.assertEqual(len(self.poll_at(11399)), 1)
        self.assertEqual(len(self.poll_at(11400)), 2)

    def test_busy_reminder_follows_an_earlier_reminder_for_the_same_mail(self):
        self.path.write_text("job-2")
        self.call.return_value = {"idle": False}
        [body] = self.poll_at(0)
        self.assertIn("job-2 #2: report", body)
        self.assertIn("job-2: busy", self.poll_at(3600)[1])

    def test_a_missed_status_does_not_end_a_busy_stretch(self):
        self.path.write_text("")
        with self.db:
            self.db.execute("DELETE FROM messages")
        self.call.return_value = {"idle": False}
        self.poll()
        self.call.side_effect = TimeoutError
        self.assertEqual(self.poll(3600), [])
        self.call.side_effect = None
        self.assertIn("job-1: busy", self.poll(3900)[0])

    def test_an_offline_coordinator_does_not_stop_the_sweep(self):
        def status(sid, action, **kwargs):
            if action == "notice":
                raise FileNotFoundError
            return {"idle": True}

        self.call.side_effect = status
        self.assertEqual(len(self.poll()), 1)

    def test_either_harness_can_run_it(self):
        for name, sid in [("PI", "pi_main"), ("CLAUDE", "claude_main")]:
            env = {f"REX_FLEET_{name}_SESSION": sid, "REX_FLEET": "t"}
            with patch.dict(sweep.os.environ, env, clear=True):
                self.assertTrue(sweep.identify())
                self.assertEqual(fleet.me, sid)
        with patch.dict(sweep.os.environ, {"REX_FLEET": "t"}, clear=True):
            self.assertFalse(sweep.identify())

    def test_timeout_skips_only_that_ticket_until_next_poll(self):
        def status(sid, action, **kwargs):
            if sid == "pi_one":
                raise TimeoutError
            return {"idle": True}

        self.call.side_effect = status
        [body] = self.poll()
        self.assertNotIn("job-1", body)
        self.assertIn("job-2 #2", body)
        self.call.side_effect = None
        self.db.execute("UPDATE messages SET created=datetime('now','-1 hour')")
        self.db.commit()
        _, retry = self.poll(3600)
        self.assertIn("job-1 #1", retry)

    def test_mail_arriving_during_status_does_not_inherit_idle_sample(self):
        self.path.write_text("job-1")

        def new_mail(sid, action):
            if sid != "pi_one":
                return {"idle": True}
            self.db.execute(
                "INSERT INTO messages(sender,recipient) VALUES('pi_main','pi_one')"
            )
            self.db.commit()
            return {"idle": True}

        self.call.side_effect = new_mail
        self.assertEqual(self.poll(), [])
        self.call.side_effect = None
        self.assertEqual(self.poll(300), [])
        self.assertEqual(self.poll(1800), [])
        [body] = self.poll(2100)
        self.assertIn("job-1 #3: idle", body)

    def test_bundle_once_even_after_restart_and_mode_change(self):
        with patch("builtins.print") as output:
            self.assertEqual(self.poll(send=False), [])
            self.assertIn("job-1 #1", output.call_args.args[0])
        [body] = self.poll()
        self.assertIn("job-1 #1", body)
        self.assertIn("job-2 #2", body)
        self.assertEqual(self.call.call_args.args, ("pi_main", "notice"))
        self.db.execute("UPDATE messages SET created=datetime('now','-1 hour')")
        self.db.commit()
        self.previous = {}
        self.call.return_value = {"idle": False}
        self.assertEqual(self.poll(), [body])
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 3
        )

    def test_receipts_survive_shift(self):
        self.path.write_text("JOB-2")
        [body] = self.poll()
        self.assertIn("job-2 #2", body)
        self.db.executescript("""
            INSERT INTO shifts(successor,predecessor,block,handoff,started)
                VALUES('pi_next','pi_main','d','{}',CURRENT_TIMESTAMP);
            UPDATE workers SET sid='pi_next' WHERE name='coordinator';
            UPDATE workers SET manager='pi_next' WHERE manager='pi_main';
            UPDATE messages SET recipient='pi_next',created=datetime('now','-1 hour')
                WHERE recipient='pi_main' AND opened IS NULL;
        """)
        fleet.me = "pi_next"
        self.epoch = sweep.ownership()
        self.previous = {}
        self.poll()
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 3
        )

    def test_transferred_report_already_answered(self):
        self.db.executescript("""
            INSERT INTO shifts(successor,predecessor,block,handoff,started)
                VALUES('pi_main','pi_old','d','{}',CURRENT_TIMESTAMP);
            INSERT INTO messages(sender,recipient) VALUES('pi_old','pi_two');
        """)
        self.epoch = sweep.ownership()
        self.path.write_text("job-2")
        self.assertEqual(self.poll(), [])

        [body] = self.poll(1800)
        self.assertIn("idle", body)

    def test_reattach_resets_offline_timer(self):
        self.path.write_text("job-1")
        self.db.execute("UPDATE messages SET created=CURRENT_TIMESTAMP")
        self.db.commit()
        self.call.side_effect = ConnectionRefusedError
        self.assertEqual(self.poll(), [])
        self.db.execute("UPDATE workers SET block='replacement' WHERE name='job-1'")
        self.db.commit()
        self.assertEqual(self.poll(300), [])

    def test_pending_shift_after_storage_still_notifies_owner(self):
        def prepare(*args, **kwargs):
            if args[0] == "Stored":
                self.db.executescript("""
                    INSERT INTO shifts(successor,predecessor,block,handoff)
                        VALUES('pi_next','pi_main','d','{}');
                """)

        with (
            patch("builtins.print", side_effect=prepare),
            self.assertRaises(SystemExit),
        ):
            self.poll()
        self.assertEqual(self.call.call_args.args, ("pi_main", "notice"))

    def test_busy_opened_and_deferred(self):
        self.call.return_value = {"idle": False}
        self.db.execute("INSERT INTO later VALUES(2,9999999999)")
        self.db.commit()
        self.assertEqual(self.poll(), [])
        self.db.execute("DELETE FROM later")
        self.db.commit()
        [body] = self.poll()
        self.assertNotIn("job-1", body)
        self.assertIn("job-2", body)

    def test_parking_attachment_and_management(self):
        self.path.write_text("job-1")
        self.db.execute("UPDATE workers SET manager='pi_other' WHERE name='job-1'")
        self.db.commit()
        self.assertEqual(self.poll(), [])
        self.assertNotIn("pi_one", [call.args[0] for call in self.call.call_args_list])
        self.db.execute("UPDATE workers SET block=NULL WHERE name='job-2'")
        self.db.commit()
        self.call.reset_mock()
        self.path.write_text("job-2")
        self.assertEqual(self.poll(), [])
        self.call.assert_not_called()

    def test_reply_idle_and_parking_reset(self):
        self.path.write_text("job-1")
        self.db.execute(
            "INSERT INTO messages(sender,recipient) VALUES('pi_main','pi_one')"
        )
        self.db.commit()
        self.assertEqual(self.poll(), [])
        self.path.write_text("")
        self.assertEqual(self.poll(1800), [])
        self.path.write_text("job-1")
        self.assertEqual(self.poll(2100), [])
        self.assertEqual(self.poll(3899), [])
        [body] = self.poll(3900)
        self.assertIn("idle", body)

    def test_offline_and_cooldown(self):
        self.path.write_text("job-1")
        self.db.execute("UPDATE messages SET created=CURRENT_TIMESTAMP WHERE id=1")
        self.db.commit()

        def status(sid, action, **kwargs):
            if sid == "pi_one":
                raise ConnectionRefusedError
            return {"idle": True}

        self.call.side_effect = status
        self.assertEqual(self.poll(), [])
        [body] = self.poll(300)
        self.assertIn("offline", body)
        self.path.write_text("job-2")
        self.assertEqual(self.poll(600), [body])
        self.db.execute(
            "UPDATE messages SET created=datetime('now','-16 minutes') WHERE sender=recipient"
        )
        self.db.commit()
        self.assertEqual(len(self.poll(1200)), 2)

    def test_shift_during_observation(self):
        def change(*args):
            self.db.execute("UPDATE workers SET sid='pi_next' WHERE name='coordinator'")
            self.db.commit()
            return {"idle": True}

        self.call.side_effect = change
        with self.assertRaises(SystemExit):
            self.poll()
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 2
        )

    def test_pending_and_undone_shifts_stop(self):
        self.db.execute(
            "INSERT INTO shifts(successor,predecessor,block,handoff) VALUES('pi_next','pi_main','d','{}')"
        )
        with self.assertRaises(SystemExit):
            self.poll()
        self.db.execute(
            "UPDATE shifts SET started=CURRENT_TIMESTAMP, undone=CURRENT_TIMESTAMP"
        )
        with self.assertRaises(SystemExit):
            self.poll()
        self.call.assert_not_called()
