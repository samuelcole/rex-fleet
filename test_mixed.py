# SPDX-License-Identifier: Apache-2.0
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import claude_bridge
import fleet


class Mixed(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(
            fleet.schema
            + "INSERT INTO workers VALUES('coordinator','pi_main',NULL,'block:m');"
        )
        self.addCleanup(patch.stopall)
        patch.multiple(
            fleet,
            db=self.db,
            state=Path(root.name),
            me="pi_main",
            fleet_name="mixed",
            create=True,
        ).start()
        patch.object(fleet, "rex_block", return_value="block:m").start()
        patch.object(
            fleet.shutil, "which", side_effect=lambda tool: "/bin/" + tool
        ).start()
        self.cmd = patch.object(
            fleet, "cmd", side_effect=[[], {"block_ids": ["block:w"]}]
        ).start()
        self.pi = patch.object(
            fleet, "pi_call", return_value={"model": "vendor/model", "idle": True}
        ).start()
        self.output = patch("builtins.print").start()

    def spawn(self):
        fleet.spawn("app-1", "claude-code/claude-opus-5-6", ".")
        return fleet.worker("app-1")["sid"]

    def test_pi_to_native_launch_and_mail(self):
        sid = self.spawn()
        args = self.cmd.call_args.args
        self.assertIn("/bin/claude", args)
        self.assertNotIn("-p", args)
        self.assertNotIn("--print", args)
        self.assertIn("REX_FLEET_PI_SESSION=", args)
        self.assertEqual(args[args.index("--model") + 1], "claude-opus-5-6")
        self.assertEqual(args[args.index("--session-id") + 1], sid[7:])
        prompt = args[args.index("--append-system-prompt") + 1]
        notice = claude_bridge.notice("mixed", [1])
        self.assertRegex(prompt, "never --auto.*merge queue")
        self.assertRegex(notice, "never --auto.*merge queue")
        self.assertIn("A merge relay never covers a production change", notice)
        fleet.assign("app-1", "Run isolated checks")
        fleet.answer("app-1", "Question?", "Reply")
        with patch.object(fleet, "me", sid):
            fleet.read(1)
            fleet.read(2)
            fleet.send("coordinator", "report", later=True)
        self.assertEqual(self.pi.call_args.args, ("pi_main", "notice"))
        self.assertIsNotNone(
            self.db.execute("SELECT due FROM later WHERE mail=3").fetchone()
        )
        fleet.read(3)
        self.assertFalse(
            self.db.execute("SELECT 1 FROM messages WHERE opened IS NULL").fetchone()
        )
        with patch.object(claude_bridge, "has_history", return_value=True):
            self.cmd.side_effect = [[], {"block_ids": ["block:again"]}]
            fleet.attach("app-1")
            self.assertIn("--resume", self.cmd.call_args.args)
            self.assertIn(sid[7:], self.cmd.call_args.args)

    def test_claude_to_pi_and_explicit_pi_override(self):
        with (
            patch.object(fleet, "check_model") as check,
            patch("pi_bridge.launch", side_effect=["block:p", "block:q"]),
        ):
            fleet.spawn("app-1", "claude-code/opus", ".", harness="pi")
            check.assert_called_once()
            self.assertTrue(fleet.is_pi(fleet.worker("app-1")["sid"]))
            with self.db:
                self.db.execute(
                    "UPDATE workers SET sid='claude_manager' WHERE name='coordinator'"
                )
            with patch.object(fleet, "me", "claude_manager"):
                fleet.spawn("app-2", "vendor/model", ".", harness="pi")
            self.assertTrue(fleet.is_pi(fleet.worker("app-2")["sid"]))

    def test_invalid_model_no_fallback(self):
        with self.assertRaises(SystemExit):
            fleet.spawn("app-1", "vendor/model", ".", harness="claude")
        self.cmd.assert_not_called()
        self.assertEqual(len(self.db.execute("SELECT * FROM workers").fetchall()), 1)

    def test_missing_session_is_offline_not_probe_failure(self):
        sid = self.spawn()
        self.cmd.side_effect = [[]]
        with self.assertRaises(ConnectionRefusedError):
            fleet.native_status(sid)

    def test_unidentified_session_is_not_evidence_of_exit(self):
        sid = self.spawn()
        for item in (
            {},
            {"sessionId": None},
            {"sessionId": 3},
            {"sessionId": " "},
            {"sessionId": "invalid"},
        ):
            with self.subTest(item=item), self.assertRaises(ValueError):
                self.cmd.side_effect = [[{"pid": 12, "status": "idle", **item}]]
                fleet.native_status(sid)

    def test_no_second_tab_while_a_session_is_unidentified(self):
        sid = self.spawn()
        other = {"sessionId": "other", "status": "idle"}
        for item in ({}, {"sessionId": None}, "text"):
            self.cmd.reset_mock()
            self.cmd.side_effect = [[other, item]]
            with self.subTest(item=item), self.assertRaisesRegex(SystemExit, "No tab"):
                fleet.attach("app-1")
            self.cmd.assert_called_once()  # Only the list: no window was opened.
        self.assertEqual(fleet.worker("app-1")["block"], "block:w")
        self.cmd.side_effect = [[other], {"block_ids": ["block:again"]}]
        fleet.attach("app-1")
        self.assertEqual(fleet.worker("app-1")["sid"], sid)
        self.assertEqual(fleet.worker("app-1")["block"], "block:again")

    def test_close_reads_any_claude_list(self):
        sid = self.spawn()
        with self.db:
            self.db.execute("INSERT INTO preclosed VALUES(?,'block:w')", (sid,))
        with patch.object(fleet.subprocess, "run") as run:
            for reply, error in (
                (None, ValueError),
                ({"data": None}, ValueError),
                ([None, {}], SystemExit),
            ):
                self.cmd.side_effect = [reply]
                with self.subTest(reply=reply), self.assertRaises(error):
                    fleet.manage("close", "app-1")
                run.assert_not_called()
                self.assertTrue(self.db.execute("SELECT 1 FROM preclosed").fetchone())
            # An unidentified session elsewhere doesn't stop a confirmed close.
            mine = {"sessionId": sid[7:], "status": "idle", "pid": 7}
            self.cmd.side_effect = [[None, {}, mine], {"child": {"pid": 7}}]
            fleet.manage("close", "app-1")
            run.assert_called_once()
        self.assertIsNone(fleet.worker("app-1")["block"])

    def test_probe_failures_are_unknown_at_either_step(self):
        sid = self.spawn()
        session = {"sessionId": sid[7:], "pid": 12, "status": "idle"}
        for failure in (
            FileNotFoundError(),
            subprocess.TimeoutExpired("probe", 1),
            subprocess.CalledProcessError(1, "probe"),
        ):
            for probe in ([failure], [[session], failure]):
                self.cmd.side_effect = probe
                with self.assertRaises(ValueError):
                    fleet.native_status(sid)

    def test_malformed_live_model_is_not_missing_metadata(self):
        sid = self.spawn()
        for model in ("", " ", 1, {}):
            with self.subTest(model=model), self.assertRaises(ValueError):
                self.cmd.side_effect = [
                    [
                        {
                            "sessionId": sid[7:],
                            "pid": 10,
                            "status": "idle",
                            "model": model,
                        }
                    ],
                    {"child": {"pid": 10}},
                ]
                fleet.native_status(sid)

    def test_live_identity_not_tab_label_or_launch_model(self):
        sid = self.spawn()
        item = {"sessionId": sid[7:], "pid": 101, "status": "idle", "model": "sonnet"}
        self.cmd.side_effect = [
            [item],
            {"child": {"pid": 102}},
            [item],
            {"child": {"pid": 101}},
            [dict(item, model=None)],
            {"child": {"pid": 101}},
        ]
        with self.assertRaises(ValueError):
            fleet.native_status(sid)
        self.assertEqual(
            fleet.native_status(sid), {"idle": True, "model": "claude-code/sonnet"}
        )
        self.assertIsNone(fleet.native_status(sid)["model"])
