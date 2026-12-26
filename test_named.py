# SPDX-License-Identifier: Apache-2.0
import contextlib
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import claude_bridge
import fleet


class NamedTests(unittest.TestCase):
    def test_claude_hook_and_prompt_identity(self):
        sid = "claude_" + str(uuid.uuid4())
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "fleets" / "trial"
            transcript = Path(temp) / "fixture.jsonl"
            submit = {
                "session_id": sid[7:],
                "hook_event_name": "UserPromptSubmit",
                "transcript_path": str(transcript),
                "prompt": "yes please",
            }
            claude_bridge.hook(state, sid, submit)
            entries = [
                {
                    "role": "assistant",
                    "content": [{"type": "text", "text": "Start APP-2?"}],
                },
                {"role": "user", "content": "yes please"},
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "content": "private"}],
                },
            ]
            transcript.write_text(
                "".join(
                    json.dumps({"sessionId": sid[7:], "uuid": str(i), "message": msg})
                    + "\n"
                    for i, msg in enumerate(entries)
                )
            )
            with patch.object(fleet, "state", state):
                self.assertEqual(
                    fleet.delegation("app-2", sid, "msg_1")["user_text"], "yes please"
                )
            claude_bridge.hook(state, sid, dict(submit, prompt="stop"))
            self.assertEqual(claude_bridge.context(state, sid), [])
            claude_bridge.wake(state, sid, 10)
            claude_bridge.wake(state, sid, 11)
            claude_bridge.forget(state, sid, 10)
            claude_bridge.forget(state, sid, 10)
            reminder = io.StringIO()
            with (
                contextlib.redirect_stderr(reminder),
                self.assertRaises(SystemExit) as result,
            ):
                claude_bridge.hook(
                    state,
                    sid,
                    {"session_id": sid[7:], "hook_event_name": "SessionStart"},
                )
            self.assertEqual(result.exception.code, 2)
            self.assertIn("--fleet trial read NUMBER", reminder.getvalue())
            self.assertIn("agent mail: 11.", reminder.getvalue())
            self.assertNotIn("yes please", reminder.getvalue())

    @patch.dict(os.environ, REX_BLOCK="block:root")
    @patch("fleet.shutil.which", return_value="/bin/claude")
    @patch("fleet.cmd")
    @patch("fleet.api", side_effect=AssertionError("unexpected OpenCode call"))
    def test_native_claude_manager_and_worker(self, api, cmd, which):
        cmd.side_effect = [
            [],
            {"block_ids": ["b1"]},
            [],
            {"block_ids": ["b2"]},
            [],
            {"block_ids": ["b3"]},
        ]
        fleet.claude_start("opus", ".")
        manager = cmd.call_args.args
        self.assertIn("--session-id", manager)
        self.assertIn(
            "UserPromptSubmit",
            json.loads(manager[manager.index("--settings") + 1])["hooks"],
        )
        fleet.me = fleet.worker("coordinator")["sid"]
        fleet.spawn("app-2", "sonnet", ".")
        worker = cmd.call_args.args
        self.assertIn("release-6:app-2", worker)
        self.assertNotIn(
            "UserPromptSubmit",
            json.loads(worker[worker.index("--settings") + 1])["hooks"],
        )
        with patch("claude_bridge.wake") as wake:
            fleet.send("app-2", "private")
            wake.assert_called_once_with(fleet.state, fleet.worker("app-2")["sid"], 1)
        fleet.attach("app-2")
        self.assertIn("--resume", cmd.call_args.args)
        self.assertIn(fleet.worker("app-2")["sid"][7:], cmd.call_args.args)
        session = {
            "sessionId": fleet.worker("app-2")["sid"][7:],
            "pid": 42,
            "status": "idle",
        }
        cmd.side_effect = [
            [dict(session, status="running")],
            [session],
            {"child": {"pid": 43}},
            [session],
            {"child": {"pid": 42}},
            [],
            {"block_ids": ["b4"]},
        ]
        with self.assertRaises(SystemExit):
            fleet.manage("close", "app-2")
        with self.assertRaises(SystemExit):
            fleet.manage("close", "app-2")
        with patch("fleet.subprocess.run") as run:
            fleet.manage("close", "app-2")
            run.assert_called_once_with(["rex", "block", "close", "b3"], check=True)
        self.assertIsNone(fleet.worker("app-2")["block"])
        fleet.attach("app-2")
        self.assertIn("--resume", cmd.call_args.args)

    def test_cli_isolation(self):
        with tempfile.TemporaryDirectory() as home:

            def register(name, session):
                env = {"HOME": home, "OPENCODE_SESSION_ID": session}
                return subprocess.run(
                    [
                        sys.executable,
                        fleet.here,
                        "--fleet",
                        name,
                        "register",
                        "coordinator",
                    ],
                    check=False,
                    env=env,
                    capture_output=True,
                    text=True,
                )

            root = Path(home) / ".local/share/rex-fleet"
            self.assertEqual(fleet.registry("default", root), root)
            for name in ("default", "release-5", "release-6"):
                self.assertEqual(register(name, "ses_" + name).returncode, 0)
                self.assertNotEqual(register(name, "ses_wrong").returncode, 0)
                db = sqlite3.connect(fleet.registry(name, root) / "fleet.sqlite3")
                self.addCleanup(db.close)
                self.assertEqual(
                    db.execute("SELECT sid FROM workers").fetchone()[0], "ses_" + name
                )
            for name in ("../escape", "x/y", ".", "Bad", "", "a" * 33):
                self.assertNotEqual(register(name, "ses_extra").returncode, 0)

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(fleet.schema)
        settings = patch.multiple(
            fleet,
            db=self.db,
            me="ses_manager",
            fleet_name="release-6",
            state=Path("/example/fleets/release-6"),
            create=True,
        )
        settings.start()
        self.addCleanup(settings.stop)

    @patch("fleet.api")
    def test_notice_commands_and_ids_are_scoped(self, api):
        fleet.register("coordinator", fleet.me, None)
        fleet.register("app-1", "ses_ticket", fleet.me)
        fleet.send("app-1", "Hello")
        notice = api.call_args.args[1]
        self.assertIn("--fleet release-6 read 1", notice["text"])
        self.assertIn("--fleet release-6 send PEER", notice["text"])
        with patch.object(fleet, "fleet_name", "release-5"):
            fleet.notify(1)
            self.assertNotEqual(notice["id"], api.call_args.args[1]["id"])
            self.assertEqual(fleet.label("app-1"), "release-5:app-1")

    @patch("fleet.pi_call")
    @patch("fleet.cmd")
    def test_pi_close_waits_for_process_exit(self, cmd, call):
        fleet.me = "pi_" + str(uuid.uuid4())
        sid = "pi_" + str(uuid.uuid4())
        with fleet.db:
            fleet.db.execute(
                "INSERT INTO workers VALUES('app-1',?,?,'block:pi')", (sid, fleet.me)
            )
        # Like Pi, this keeps running for a while after accepting the close.
        process = subprocess.Popen(
            [sys.executable, "-c", "import sys,time; sys.stdin.read(); time.sleep(.3)"],
            stdin=subprocess.PIPE,
        )
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        cmd.return_value = {"child": {"pid": process.pid}}

        with (
            patch.object(fleet, "exit_timeout", 0.1),
            self.assertRaisesRegex(SystemExit, "still running"),
        ):
            fleet.manage("close", "app-1")
        self.assertEqual(fleet.worker("app-1")["block"], "block:pi")

        def close(*args):
            process.stdin.close()
            # Reap the child, as Rex does for a pane's process.
            threading.Thread(target=process.wait).start()

        call.side_effect = close
        fleet.manage("close", "app-1")
        self.assertIsNotNone(process.returncode)
        self.assertIsNone(fleet.worker("app-1")["block"])

    @patch.dict(os.environ, REX_BLOCK="block:root")
    @patch("fleet.shutil.which", return_value="/bin/pi")
    @patch(
        "pi_bridge.launch", side_effect=["block:manager", "block:worker", "block:again"]
    )
    @patch("fleet.pi_call")
    @patch("fleet.cmd", return_value={"child": None})
    @patch("fleet.api", side_effect=AssertionError("unexpected OpenCode call"))
    def test_pi_lifecycle(self, api, cmd, call, launch, which):
        fleet.pi_start("vendor/manager", ".")
        fleet.me = fleet.worker("coordinator")["sid"]
        fleet.spawn("app-1", "vendor/worker", ".")
        sid = fleet.worker("app-1")["sid"]
        self.assertNotEqual(sid, fleet.me)
        self.assertEqual(launch.call_args.args[3], "release-6:app-1")
        call.return_value = [{"type": "user", "text": "Start APP-1", "id": "msg_123"}]
        fleet.assign("app-1", "msg_123", "Private brief")
        self.assertEqual(call.call_args.args, (sid, "notice"))
        self.assertNotIn("Private brief", json.dumps(call.call_args.kwargs))
        with patch.object(fleet, "me", sid):
            fleet.read(1)
            self.assertEqual(call.call_args.args, (sid, "read"))
            self.assertEqual(call.call_args.kwargs, {"mail": 1})
            fleet.send("coordinator", "Hi")
            self.assertEqual(
                call.call_args.args, (fleet.worker("coordinator")["sid"], "notice")
            )
            with self.assertRaises(SystemExit):
                fleet.spawn("app-2", "vendor/worker", ".")
        with patch("fleet.pi_call", side_effect=ValueError("Unknown Fleet operation")):
            fleet.read(2)  # A tab with the old extension still reads mail.
        call.reset_mock()
        fleet.notify(1)
        call.assert_not_called()
        call.return_value = "vendor/new"
        fleet.manage("switch", "app-1", "vendor/new")
        fleet.manage("close", "app-1")
        fleet.attach("app-1")
        self.assertEqual(launch.call_args.args[1]["model"], "vendor/new")
        self.assertEqual(fleet.worker("app-1")["sid"], sid)
        with self.assertRaises(SystemExit):
            fleet.handover("ses_other")
