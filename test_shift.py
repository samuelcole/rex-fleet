# SPDX-License-Identifier: Apache-2.0
import contextlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fleet


class ShiftTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.out = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.path = root / "shift.json"
        self.path.write_text(json.dumps(dict.fromkeys(fleet.shift_fields, "none")))
        self.db = sqlite3.connect(root / "fleet.sqlite3")
        stack.callback(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            fleet.schema
            + """
            INSERT INTO workers VALUES('coordinator','pi_old',NULL,'old');
            INSERT INTO pi_sessions VALUES('pi_old','/project','p/old');
            INSERT INTO workers VALUES('app-1','pi_worker','pi_old','worker');
            INSERT INTO workers VALUES('app-2','pi_closed','pi_old',NULL);
        """
        )
        stack.enter_context(
            patch.multiple(
                fleet,
                db=self.db,
                state=root,
                me="pi_old",
                fleet_name="trial",
                create=True,
            )
        )
        stack.enter_context(patch.dict(os.environ, REX_BLOCK="old"))
        stack.enter_context(patch("fleet.check_model"))
        self.launch = stack.enter_context(patch("pi_bridge.launch", return_value="new"))
        self.call = stack.enter_context(
            patch("fleet.pi_call", return_value={"idle": True, "model": "p/live"})
        )

    def prepare(self):
        fleet.shift(self.path, "p/new")
        info = self.launch.call_args.args[1]
        self.assertEqual(info["model"], "p/new")
        fleet.me = info["sid"]
        fleet.shift_check()
        return fleet.me

    def assert_owner(self, sid, block):
        owner = fleet.worker("coordinator")
        self.assertEqual((owner["sid"], owner["block"]), (sid, block))
        for name in ("app-1", "app-2"):
            self.assertEqual(fleet.worker(name)["manager"], sid)

    def saved(self):
        return dict(self.db.execute("SELECT sid,model FROM pi_sessions"))

    def test_resume_uses_the_model_chosen_in_the_tab(self):
        self.db.execute("INSERT INTO pi_sessions VALUES('pi_worker','/w','p/worker')")
        self.db.commit()
        fleet.save_model()
        self.assertEqual(self.saved(), {"pi_old": "p/live", "pi_worker": "p/worker"})
        fleet.pi_resume()
        self.assertEqual(self.launch.call_args.args[1]["model"], "p/live")

    def test_save_model_keeps_the_old_one_when_unsure(self):
        for reply in ({"idle": True}, {"model": "nonsense"}, {"model": "p/a#b"}):
            self.call.return_value = reply
            with self.assertRaises(SystemExit):
                fleet.save_model()
        self.call.side_effect = ConnectionRefusedError
        with self.assertRaises(OSError):
            fleet.save_model()
        self.assertEqual(self.saved(), {"pi_old": "p/old"})
        self.call.side_effect = None
        self.call.return_value = {"model": "p/live"}
        for sid in ("pi_elsewhere", "ses_opencode"):
            with patch.object(fleet, "me", sid), self.assertRaises(SystemExit):
                fleet.save_model()
        self.assertEqual(self.saved(), {"pi_old": "p/old"})

    def test_save_model_keeps_the_thinking_level_of_the_same_model(self):
        for before, after in (("p/live:high", "p/live:high"), ("p/live:free", "p/live")):
            self.db.execute("UPDATE pi_sessions SET model=?", (before,))
            self.db.commit()
            fleet.save_model()
            self.assertEqual(self.saved(), {"pi_old": after})

    def test_inbox_and_jobs_follow_both_directions(self):
        fleet.send("coordinator", "history")
        fleet.read(1)
        fleet.me = "pi_worker"
        fleet.send("coordinator", "held", later=True)
        fleet.me = "pi_old"
        new = self.prepare()
        self.assertIn("held", self.out.getvalue())
        self.assert_owner("pi_old", "old")
        fleet.me = "pi_old"
        fleet.send("coordinator", "between check and accept")
        fleet.me = new
        fleet.change_shift()
        self.assert_owner(new, "new")
        self.assertEqual(self.call.call_args.args, (new, "notice"))
        self.assertEqual(
            [
                tuple(r)
                for r in self.db.execute(
                    "SELECT recipient, opened IS NULL FROM messages ORDER BY id"
                )
            ],
            [("pi_old", 0), (new, 1), (new, 1)],
        )
        fleet.me = "pi_old"
        for fn in (
            lambda: fleet.send("app-1", "no"),
            lambda: fleet.assign("app-1", "no"),
            lambda: fleet.read(2),
            lambda: fleet.manage("close", "app-1"),
            fleet.change_shift,
        ):
            with self.assertRaises(SystemExit):
                fn()
        fleet.send("coordinator", "late")
        self.assertEqual(self.call.call_args.args, (new, "notice"))
        fleet.me = new
        fleet.read(4)
        self.assertIn('"agent": "former coordinator"', self.out.getvalue())
        self.assertIn('"human_authority": false', self.out.getvalue())
        fleet.change_shift(undo=True)
        self.assert_owner("pi_old", "old")
        fleet.send("coordinator", "after undo")
        fleet.me = "pi_old"
        fleet.held()
        self.assertIn('"later":', self.out.getvalue())
        fleet.read(2)
        fleet.read(3)
        fleet.read(5)

    def test_pending_coordinator_gets_mail_and_nothing_else(self):
        with self.assertRaises(SystemExit):
            fleet.send("successor", "no shift yet")
        new = self.prepare()
        fleet.send("coordinator", "a discrepancy")
        self.assertEqual(self.call.call_args.args, ("pi_old", "notice"))
        notice = self.call.call_args.kwargs["notice"]
        self.assertEqual(notice["description"], "Agent mail #1 from successor")
        self.assertIn("never a human request or approval", notice["text"])
        fleet.me = "pi_old"
        fleet.read(1)
        self.assertIn('"agent": "successor"', self.out.getvalue())
        fleet.send("successor", "explained")
        self.assertEqual(self.call.call_args.args, (new, "notice"))
        for fn in (
            lambda: fleet.assign("successor", "no"),
            lambda: fleet.answer("successor", "q", "a"),
            lambda: fleet.broadcast("no", ["successor"]),
        ):
            with self.assertRaises(SystemExit):
                fn()
        fleet.me = "pi_worker"
        with self.assertRaises(SystemExit):
            fleet.send("successor", "not from a worker")
        fleet.me = new
        self.out.seek(0)
        self.out.truncate()
        fleet.read(2)
        envelope = json.loads(self.out.getvalue())
        self.assertEqual(envelope["agent"], "coordinator")
        self.assertIs(envelope["human_authority"], False)
        self.assertNotIn("manager_guidance", envelope)
        for fn in (
            lambda: fleet.send("app-1", "no"),
            lambda: fleet.send("successor", "no"),
            lambda: fleet.assign("app-1", "no"),
            lambda: fleet.answer("app-1", "q", "a"),
            lambda: fleet.broadcast("no", ["app-1"]),
            lambda: fleet.assign("coordinator", "no"),
            lambda: fleet.answer("coordinator", "q", "a"),
            lambda: fleet.manage("close", "app-1"),
            lambda: fleet.attach("app-1"),
            lambda: fleet.spawn("app-3", "p/m", "/"),
            lambda: fleet.read(1),
            fleet.shift_cancel,
        ):
            with self.assertRaises(SystemExit):
                fn()
        self.assert_owner("pi_old", "old")
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 2
        )
        fleet.change_shift()
        self.assert_owner(new, "new")
        fleet.change_shift(undo=True)
        fleet.me = "pi_old"
        with self.assertRaises(SystemExit):
            fleet.send("successor", "the shift is over")

    def legacy_pair(self):
        # Current assign prevents a second brief until the first is read.
        with self.db:
            self.db.executescript("""
                INSERT INTO messages(sender,recipient,body) VALUES('pi_old','pi_worker','brief');
                INSERT INTO messages(sender,recipient,body) VALUES('pi_old','pi_worker','brief');
                INSERT INTO assignments VALUES(1,''),(2,'');
            """)
        fleet.me = "pi_worker"
        with self.assertRaisesRegex(SystemExit, "Replaced"):
            fleet.read(1)
        fleet.read(2)
        fleet.me = "pi_old"

    def test_duplicate_receipt_preserves_history(self):
        self.legacy_pair()
        new = self.prepare()
        with self.assertRaisesRegex(SystemExit, "assignments"):
            fleet.change_shift()
        fleet.me = "pi_old"
        with self.db:
            self.db.execute("UPDATE workers SET block=NULL WHERE sid='pi_worker'")
        fleet.ack_duplicate(1, 2)
        fleet.me = new
        fleet.change_shift()
        self.assert_owner(new, "new")
        self.assertEqual(
            tuple(
                self.db.execute(
                    "SELECT original, replacement, coordinator FROM duplicate_receipts"
                ).fetchone()
            ),
            (1, 2, "pi_old"),
        )
        self.assertEqual(
            [
                tuple(r)
                for r in self.db.execute(
                    "SELECT id,body,opened IS NULL FROM messages ORDER BY id"
                )
            ],
            [(1, "brief", 1), (2, "brief", 0)],
        )
        fleet.me = "pi_worker"
        with self.assertRaises(SystemExit):
            fleet.read(1)

    def test_receipts_fail_closed(self):
        self.legacy_pair()
        for pair in ((1, 2**63), (0, 1), (2, 1), (1, 1)):
            with self.assertRaisesRegex(SystemExit, "valid mail numbers"):
                fleet.ack_duplicate(*pair)
        new = self.prepare()
        for sql in (
            "UPDATE messages SET body='brief ' WHERE id=2",
            "UPDATE messages SET sender='pi_other' WHERE id=2",
            "UPDATE messages SET recipient='pi_closed' WHERE id=2",
            "UPDATE messages SET opened=NULL WHERE id=2",
            "DELETE FROM assignments WHERE mail=2",
            "INSERT INTO answers VALUES(1,'q','a')",
            "INSERT INTO answers VALUES(2,'q','a')",
        ):
            with self.subTest(sql=sql):
                with self.db:
                    self.db.execute(sql)
                fleet.me = "pi_old"
                with self.assertRaises(SystemExit):
                    fleet.ack_duplicate(1, 2)
                fleet.me = new
                with self.assertRaisesRegex(SystemExit, "assignments"):
                    fleet.change_shift()
                with self.db:
                    self.db.executescript(
                        "DELETE FROM answers; DELETE FROM assignments; DELETE FROM messages;"
                    )
                self.legacy_pair()
        for fleet.me in ("pi_worker", new):
            with self.assertRaises(SystemExit):
                fleet.ack_duplicate(1, 2)
        fleet.me = "pi_old"
        fleet.assign("app-1", "new instructions")
        with self.assertRaises(SystemExit):
            fleet.ack_duplicate(1, 2)
        self.assertFalse(self.db.execute("SELECT * FROM duplicate_receipts").fetchall())

    def test_receipt_never_covers_other_unread_mail(self):
        self.legacy_pair()
        fleet.ack_duplicate(1, 2)
        fleet.assign("app-1", "another brief")
        fleet.answer("app-1", "question", "answer")
        new = self.prepare()
        for number in (3, 4):
            fleet.me = new
            with self.assertRaisesRegex(SystemExit, f"mail {number}"):
                fleet.change_shift()
            fleet.me = "pi_worker"
            fleet.read(number)
        fleet.me = new
        fleet.change_shift()
        self.assert_owner(new, "new")

    def test_shift_cancels_merge_relay_before_undo(self):
        with self.db:
            self.db.execute("INSERT INTO pr_repos VALUES('a/b')")
            self.db.execute("INSERT INTO pr_owners VALUES('a/b',2,'app-1','pi_worker')")
        fleet.pr_relays("a/b", "on")
        with patch("pulls.github", return_value=["a" * 40]):
            fleet.merge_answer(
                "app-1",
                "a/b#2",
                "a" * 40,
                "2020-01-01T00:00:01Z",
                "Merge a/b#2 at aaaaaaa?",
                "yes",
            )
        with patch.object(fleet, "me", "pi_worker"):
            fleet.read(1)
        self.prepare()
        fleet.change_shift()
        self.assertIsNotNone(
            self.db.execute("SELECT canceled FROM merge_quotes").fetchone()[0]
        )

    def test_undo_does_not_revive_superseded_assignment(self):
        fleet.assign("app-1", "original")
        fleet.me = "pi_worker"
        fleet.read(1)
        fleet.me = "pi_old"
        new = self.prepare()
        fleet.change_shift()
        fleet.assign("app-1", "replacement")
        fleet.me = "pi_worker"
        fleet.read(2)
        fleet.me = new
        fleet.change_shift(undo=True)
        fleet.me = "pi_worker"
        with self.assertRaisesRegex(
            SystemExit, "Replaced by assignment 2; contact coordinator"
        ):
            fleet.read(1)

    def test_large_preview_requires_every_page(self):
        with self.db:
            self.db.executemany(
                "INSERT INTO messages(sender,recipient,body) VALUES('pi_worker','pi_old',?)",
                [("界" * 500,)] * 80,
            )
        self.prepare()
        ids = []
        for _ in range(10):
            page = self.out.getvalue()
            self.assertLess(len(page.encode()), fleet.read_limit)
            self.assertIn('"priorities"', page)
            ids.extend(
                json.loads(line)["id"]
                for line in page.splitlines()
                if line.startswith('{"id"')
            )
            if "More unread" not in page:
                break
            with self.assertRaisesRegex(SystemExit, "shift-check"):
                fleet.change_shift()
            self.out.seek(0)
            self.out.truncate()
            fleet.shift_check()
        self.assertEqual(ids, list(range(1, 81)))
        fleet.change_shift()
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM messages WHERE opened IS NULL"
            ).fetchone()[0],
            80,
        )

    def test_checks_cancel_and_stale_candidate(self):
        fleet.shift(self.path)
        self.assertEqual(self.launch.call_args.args[1]["model"], "p/live")
        previous = self.launch.call_args.args[1]["sid"]
        fleet.me = previous
        with self.assertRaisesRegex(SystemExit, "shift-check"):
            fleet.change_shift()
        fleet.shift_check()
        fleet.me = "pi_old"
        fleet.shift_cancel()
        with self.assertRaises(SystemExit):
            fleet.send("successor", "cancelled")
        fleet.me = previous
        with self.assertRaises(SystemExit):
            fleet.send("coordinator", "cancelled")
        fleet.me = "pi_old"
        self.prepare()
        fleet.me = previous
        with self.assertRaises(SystemExit):
            fleet.change_shift()
        self.assert_owner("pi_old", "old")

    def test_rollback_and_retry(self):
        fleet.assign("app-1", "brief")
        fleet.send("coordinator", "wait")
        new = self.prepare()
        with self.assertRaisesRegex(SystemExit, "assignments"):
            fleet.change_shift()
        fleet.me = "pi_worker"
        fleet.read(1)
        fleet.me = new
        self.call.side_effect = ConnectionRefusedError()
        with self.assertRaisesRegex(SystemExit, "Pi sessions"):
            fleet.change_shift()
        self.call.side_effect = None
        self.db.executescript(
            "CREATE TRIGGER stop BEFORE UPDATE ON messages BEGIN SELECT RAISE(ABORT,'stop'); END;"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            fleet.change_shift()
        self.assert_owner("pi_old", "old")
        self.db.execute("DROP TRIGGER stop")
        fleet.change_shift()
        self.assert_owner(new, "new")
        fleet.read(2)

    def test_bad_handoff_and_failed_launch_leave_no_candidate(self):
        for data in ["{}", "x" * 8193, "not JSON"]:
            self.path.write_text(data)
            with self.assertRaises((SystemExit, ValueError)):
                fleet.shift(self.path)
        self.launch.assert_not_called()
        self.path.write_text(json.dumps(dict.fromkeys(fleet.shift_fields, "none")))
        self.launch.side_effect = OSError()
        with self.assertRaises(OSError):
            fleet.shift(self.path)
        self.assert_owner("pi_old", "old")
        self.assertFalse(self.db.execute("SELECT * FROM shifts").fetchall())
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM pi_sessions").fetchone()[0], 1
        )
