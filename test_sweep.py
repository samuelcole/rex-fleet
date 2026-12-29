# SPDX-License-Identifier: Apache-2.0
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fleet
import sweep


class SweepTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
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

    def test_no_status_request_without_direct_mail(self):
        self.db.execute("DELETE FROM messages WHERE id=2")
        self.db.commit()
        [body] = self.poll()
        self.assertIn("job-1 #1", body)
        self.assertNotIn(
            ("pi_two", "status"), [call.args for call in self.call.call_args_list]
        )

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

        def new_mail(*args):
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
        self.call.assert_not_called()
        self.db.execute("UPDATE workers SET block=NULL WHERE name='job-2'")
        self.db.commit()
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
