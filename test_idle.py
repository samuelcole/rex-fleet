# SPDX-License-Identifier: Apache-2.0
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import fleet
import idle


class IdleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.plan = Path(tmp.name) / "plan.json"
        self.plan.write_text('{"jobs":[]}')
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            fleet.schema
            + "INSERT INTO workers VALUES('coordinator','pi_main',NULL,'a');"
        )
        self.addCleanup(patch.stopall)
        patch.object(fleet, "me", "pi_main", create=True).start()
        patch.object(fleet, "db", self.db, create=True).start()
        self.call = patch.object(fleet, "pi_call", return_value={"idle": True}).start()
        self.notify = patch.object(fleet, "notify").start()
        self.tick = patch.object(idle.time, "monotonic").start()
        self.log = patch("builtins.print").start()
        self.monitor = idle.Monitor()

    def poll(self, *times, send=True):
        for tick in times:
            self.tick.return_value = tick
            self.monitor.poll(self.plan, send)
        return [row[0] for row in self.db.execute("SELECT body FROM messages")]

    def worker(self):
        with self.db:
            self.db.execute(
                "INSERT INTO workers VALUES('app-1','pi_other','pi_main','b')"
            )

    def test_native_activity_counts_without_pi_probe(self):
        self.worker()
        with self.db:
            self.db.execute("UPDATE workers SET sid='claude_native' WHERE name='app-1'")
        with patch.object(
            fleet, "native_status", create=True, return_value={"idle": False}
        ) as status:
            self.assertFalse(self.poll(0, 300, 600, 900))
            self.assertEqual(self.monitor.seconds["busy"], 900)
            status.side_effect = ValueError("wrong tab")
            self.assertEqual(idle.activity(idle.snapshot(), self.plan), "unknown")
            status.side_effect = None
            status.return_value = {"idle": True}
            self.assertEqual(len(self.poll(1200, 1500, 1800, 2100)), 1)

    def test_empty_watchlist_no_workers_no_mail(self):
        self.assertFalse(self.poll(0, 300, 600))
        first = self.poll(900)
        self.assertEqual(len(first), 1)
        self.assertIn("not approval", first[0])
        self.notify.assert_called_once_with(1)
        self.assertEqual(self.monitor.seconds["idle"], 900)
        self.poll(1200, 1500)
        self.assertEqual(self.notify.call_count, 1)

    def test_dry_run_and_concurrent_sweeps(self):
        self.worker()
        self.assertFalse(self.poll(0, 300, 600, 900, send=False))
        self.notify.assert_not_called()
        self.poll(1200)
        self.monitor = idle.Monitor()
        self.assertEqual(len(self.poll(1300, 1600, 1900, 2200)), 1)
        with self.db:
            self.db.execute("UPDATE messages SET created=datetime('now','-2 hours')")
        self.assertEqual(len(self.poll(2500)), 1)
        with self.db:
            self.db.execute("UPDATE messages SET opened='yes'")
        self.assertEqual(len(self.poll(2800)), 2)

    def test_busy_worker_and_background_job(self):
        self.worker()
        self.call.side_effect = lambda sid, _: {"idle": sid == "pi_main"}
        self.assertFalse(self.poll(0, 300, 600, 900))
        self.assertEqual(self.monitor.seconds["busy"], 900)
        self.call.side_effect = None
        self.plan.write_text('{"jobs":[42]}')
        with patch.object(idle.os, "kill") as probe:
            self.assertFalse(self.poll(1200, 1500, 1800, 2100))
            probe.assert_called_with(42, 0)
            probe.side_effect = ProcessLookupError()
            self.assertEqual(len(self.poll(2400, 2700, 3000, 3300)), 1)

    def test_invalid_plan_and_offline_are_not_idle(self):
        self.plan.write_text('{"jobs":[-1]}')
        self.assertIn("Cannot confirm", self.poll(0, 300, 600, 900)[0])
        self.plan.write_text('{"jobs":[]}')
        self.call.side_effect = TimeoutError()
        self.assertEqual(idle.activity(idle.snapshot(), self.plan), "unknown")

    def test_block_requires_reason_and_expires(self):
        now = int(time.time())
        self.plan.write_text(json.dumps({"jobs": [], "blocked_until": now + 300}))
        with self.assertRaises(ValueError):
            idle.plan(self.plan, now)
        self.plan.write_text(
            json.dumps(
                {"jobs": [], "blocked_until": now + 300, "reason": "approval pending"}
            )
        )
        self.assertFalse(self.poll(0, 300, 600, 900))
        self.assertEqual(idle.plan(self.plan, now + 301), "idle")
        self.plan.write_text(
            json.dumps({"jobs": [], "blocked_until": now + 7200, "reason": "too far"})
        )
        with self.assertRaises(ValueError):
            idle.plan(self.plan, now)

    def test_gap_and_new_worker_reset_idle_clock(self):
        self.poll(0, 300, 600)
        self.worker()
        self.assertFalse(self.poll(900, 1200, 2100))
        self.assertGreaterEqual(self.monitor.seconds["unsampled"], 900)
        self.assertEqual(len(self.poll(2400, 2700, 3000)), 1)

    def test_change_between_sample_and_send(self):
        self.poll(0, 300, 600)
        self.call.side_effect = lambda *_: self.worker() or {"idle": True}
        self.assertFalse(self.poll(900))
        with self.db:
            self.db.execute("UPDATE workers SET sid='pi_new' WHERE name='coordinator'")
        with self.assertRaises(SystemExit):
            self.poll(1200)
        self.notify.assert_not_called()
