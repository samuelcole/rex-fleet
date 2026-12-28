# SPDX-License-Identifier: Apache-2.0
import sqlite3
import subprocess
import unittest
from unittest.mock import patch

import fleet
import pulls


class PullTests(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.executescript(fleet.schema)
        db.executemany(
            "INSERT INTO workers VALUES(?,?,?,?)",
            [
                ("coordinator", "pi_manager", None, "m"),
                ("app-1", "pi_one", "pi_manager", "a"),
                ("app-2", "claude_two", "pi_manager", "b"),
                ("app-3", "ses_three", "pi_manager", "c"),
            ],
        )
        db.commit()
        self.addCleanup(db.close)
        self.addCleanup(patch.stopall)
        patch.object(fleet, "db", db, create=True).start()
        patch.object(fleet, "me", "pi_manager", create=True).start()
        self.pi = patch.object(fleet, "pi_call", return_value={"idle": True}).start()
        self.gh = patch.object(
            pulls,
            "github",
            return_value=[
                '[{"number":1,"draft":true}]',
                '[{"number":2,"draft":false}]',
            ],
        ).start()
        patch("builtins.print").start()
        pulls.track(fleet, ["A/B"])

    def test_draft_and_regular_across_pages(self):
        self.assertEqual(
            pulls.inspect(fleet)[1], ["a/b#1 (draft): no owner", "a/b#2: no owner"]
        )
        pulls.own(fleet, "app-1", ["a/B#1", "a/b#2"])
        with self.assertRaisesRegex(SystemExit, "pr-release"):
            fleet.manage("close", "app-1")
        self.pi.return_value = {"idle": False}
        pulls.check(fleet)
        self.pi.side_effect = ConnectionRefusedError()
        self.assertEqual(len(pulls.inspect(fleet)[1]), 2)
        with self.assertRaises(SystemExit):
            pulls.check(fleet)

    def test_transfer_shift_and_reopen(self):
        pulls.own(fleet, "app-1", ["a/b#1"])
        pulls.own(fleet, "coordinator", ["a/b#1", "a/b#2"])
        with (
            patch.object(fleet, "me", "pi_one"),
            self.assertRaisesRegex(SystemExit, "pr-release"),
        ):
            fleet.pre_closed()
        with fleet.db:
            fleet.db.execute("UPDATE workers SET sid='pi_new' WHERE name='coordinator'")
        with self.assertRaises(SystemExit):
            pulls.check(fleet)
        fleet.me = "pi_new"
        pulls.check(fleet)
        self.gh.return_value = ["open"]
        with self.assertRaises(SystemExit):
            pulls.release(fleet, "a/b#1")
        self.gh.return_value = ["closed"]
        pulls.release(fleet, "a/b#1")
        self.gh.return_value = ['[{"number":1,"draft":false}]']
        self.assertEqual(pulls.inspect(fleet)[1], ["a/b#1: no owner"])

    def test_no_silent_detach_or_replacement(self):
        pulls.own(fleet, "app-1", ["a/b#1"])
        with fleet.db:
            fleet.db.execute("UPDATE workers SET block=NULL WHERE name='app-1'")
        with self.assertRaises(SystemExit):
            pulls.own(fleet, "app-1", ["a/b#2"])
        with fleet.db:
            fleet.db.execute(
                "UPDATE workers SET sid='pi_new',block='d' WHERE name='app-1'"
            )
        self.assertIn("not verified", pulls.inspect(fleet)[1][0])
        fleet.me = "pi_new"
        with self.assertRaises(SystemExit):
            pulls.own(fleet, "app-1", ["a/b#1"])
        with self.assertRaises(SystemExit):
            pulls.release(fleet, "a/b#1")

    def test_invalid_batch_rolls_back(self):
        for value in [
            "a/..#1",
            "a/b#0",
            "a/b#-1",
            "--x/y#2",
            "a/b#2\n",
            "a/b?x#1",
            "a/b#1/2",
        ]:
            with self.assertRaises(ValueError):
                pulls.own(fleet, "app-1", ["a/b#1", value])
        with self.assertRaises(SystemExit):
            pulls.own(fleet, "app-1", ["other/b#1"])
        pulls.guard(fleet, "app-1")

    def test_cannot_mistake_errors_for_no_open_prs(self):
        for response in [[], ["{}"], ["[]", "oops"], ['[{"number":1}]']]:
            self.gh.return_value = response
            with self.assertRaises(SystemExit):
                pulls.check(fleet)
        self.gh.side_effect = subprocess.TimeoutExpired("gh", 60)
        with self.assertRaises(SystemExit):
            pulls.check(fleet)

    def test_pre_close_is_worker_only_and_invalidated_by_mail(self):
        self.gh.return_value = ["[]"]
        with self.assertRaises(SystemExit):
            fleet.pre_closed()
        with patch.object(fleet, "me", "pi_one"):
            fleet.pre_closed()
        with patch.object(fleet, "notify"):
            fleet.send("app-1", "Another task")
        with self.assertRaisesRegex(SystemExit, "pre-closed"):
            fleet.manage("close", "app-1")
        with (
            patch.object(fleet, "me", "pi_one"),
            self.assertRaisesRegex(SystemExit, "outstanding mail"),
        ):
            fleet.pre_closed()

    def test_close_checks_fresh_coverage_and_block(self):
        with patch.object(fleet, "me", "pi_one"):
            fleet.pre_closed()
        with self.assertRaisesRegex(SystemExit, "coverage incomplete"):
            fleet.manage("close", "app-1")
        self.gh.return_value = ["[]"]
        with fleet.db:
            fleet.db.execute("UPDATE workers SET block='other' WHERE name='app-1'")
        with self.assertRaisesRegex(SystemExit, "pre-closed"):
            fleet.manage("close", "app-1")

    def test_other_clients(self):
        with patch.object(fleet, "cmd") as cmd, patch.object(fleet, "api") as api:
            cmd.side_effect = [
                {"child": {"pid": 42}},
                [{"sessionId": "two", "pid": 42}],
                {"child": {"name": "opencode", "pid": 4}},
            ]
            api.return_value = {"id": "ses_three"}
            pulls.own(fleet, "app-2", ["a/b#1"])
            pulls.own(fleet, "app-3", ["a/b#2"])
            cmd.side_effect = [
                {"child": {"pid": 40}},
                [{"sessionId": "two", "pid": 42}],
                {"child": None},
            ]
            self.assertEqual(len(pulls.inspect(fleet)[1]), 2)

    def test_watch_deduplicates_and_rearms(self):
        with (
            patch.object(fleet, "send") as send,
            patch.object(
                pulls.time, "sleep", side_effect=[None, None, None, KeyboardInterrupt]
            ),
        ):
            self.gh.side_effect = [['[{"number":1,"draft":true}]']] * 2 + [
                ["[]"],
                ['[{"number":1,"draft":true}]'],
            ]
            with self.assertRaises(KeyboardInterrupt):
                pulls.watch(fleet)
            self.assertEqual(send.call_count, 2)
