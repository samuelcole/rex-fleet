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
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import claude_bridge
import fleet


class NamedTests(unittest.TestCase):
    def test_claude_hook_delivers_unread_mail(self):
        sid = "claude_" + str(uuid.uuid4())
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "fleets" / "trial"
            claude_bridge.wake(state, sid, 10)
            claude_bridge.wake(state, sid, 11)
            claude_bridge.forget(state, sid, 10)
            claude_bridge.forget(state, sid, 10)
            reminder = io.StringIO()
            with (
                patch.object(claude_bridge, "quiet", 0.01),
                contextlib.redirect_stderr(reminder),
                self.assertRaises(SystemExit) as result,
            ):
                claude_bridge.hook(
                    state,
                    sid,
                    {"session_id": sid[7:], "hook_event_name": "SessionStart"},
                )
            self.assertEqual(result.exception.code, 2)
            self.assertIn("--fleet trial read to read all", reminder.getvalue())
            self.assertIn("agent mail: 11.", reminder.getvalue())

    def test_claude_hook_wakes_once_for_a_burst(self):
        sid = "claude_" + str(uuid.uuid4())
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "fleets" / "trial"
            claude_bridge.wake(state, sid, 1)
            timers = [
                threading.Timer(0.1 * n, claude_bridge.wake, (state, sid, n + 1))
                for n in (1, 2)
            ]
            reminder = io.StringIO()
            with (
                patch.object(claude_bridge, "quiet", 0.5),
                contextlib.redirect_stderr(reminder),
                self.assertRaises(SystemExit),
            ):
                for timer in timers:
                    timer.start()
                claude_bridge.hook(
                    state, sid, {"session_id": sid[7:], "hook_event_name": "Stop"}
                )
            self.assertIn("agent mail: 1, 2, 3.", reminder.getvalue())

    def test_claude_hook_holds_later_mail(self):
        sid = "claude_" + str(uuid.uuid4())

        def run(state, event="Stop"):
            out, err = io.StringIO(), io.StringIO()
            code = None
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    claude_bridge.hook(
                        state, sid, {"session_id": sid[7:], "hook_event_name": event}
                    )
                except SystemExit as exit:
                    code = exit.code
            return code, out.getvalue() + err.getvalue()

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(claude_bridge, "quiet", 0.01),
        ):
            state = Path(temp) / "fleets" / "trial"
            folder, address = claude_bridge.paths(state, sid)
            # Not due: the listener keeps waiting.
            claude_bridge.wake(state, sid, 1, time.time() + 60)
            stop = threading.Timer(0.3, claude_bridge.signal_hook, (address, b"quit"))
            stop.start()
            self.assertEqual(run(state), (None, ""))
            # The next turn gets it, once.
            code, text = run(state, "UserPromptSubmit")
            self.assertIsNone(code)
            self.assertIn("held agent mail: 1.", text)
            self.assertEqual(run(state, "UserPromptSubmit"), (None, ""))
            # Other mail takes it along.
            claude_bridge.wake(state, sid, 2, time.time() + 60)
            claude_bridge.wake(state, sid, 3)
            code, text = run(state)
            self.assertEqual(code, 2)
            self.assertIn("agent mail: 2, 3.", text)
            # The time limit wakes it, also after a restart.
            claude_bridge.wake(state, sid, 4, time.time() + 0.2)
            code, text = run(state, "SessionStart")
            self.assertEqual(code, 2)
            self.assertIn("agent mail: 4.", text)
            # Read mail is forgotten.
            claude_bridge.wake(state, sid, 5, time.time() + 60)
            claude_bridge.forget(state, sid, 5)
            self.assertEqual(run(state, "UserPromptSubmit"), (None, ""))

    def test_claude_first_due_bundles_newer_mail_once(self):
        sid = "claude_" + str(uuid.uuid4())
        with (
            tempfile.TemporaryDirectory() as temp,
            patch("claude_bridge.time.time") as now,
            patch.dict(os.environ),
        ):
            os.environ.pop("REX_FLEET_LATER_SECONDS", None)
            fleet.state = Path(temp) / "fleets" / "trial"
            folder, _ = claude_bridge.paths(fleet.state, sid)
            with self.db:
                self.db.executemany(
                    "INSERT INTO workers VALUES(?,?,?,?)",
                    [("coordinator", fleet.me, None, "m"), ("app-1", sid, fleet.me, "w")],
                )
            now.return_value = 1000
            fleet.send("app-1", "first", later=True)
            now.return_value = 1240
            fleet.send("app-1", "second", later=True)
            self.assertEqual(claude_bridge.until_due(folder), 60)
            now.return_value = 1300
            self.assertEqual(claude_bridge.until_due(folder), 0)
            self.assertEqual(claude_bridge.take(folder, "mail", "later"), [1, 2])
            now.return_value = 1540
            self.assertIsNone(claude_bridge.until_due(folder))
            self.assertEqual(claude_bridge.take(folder, "mail", "later"), [])

    def test_claude_held_marker_survives_a_concurrent_retry(self):
        sid = "claude_" + str(uuid.uuid4())
        replace = Path.replace
        retried = []

        def retry_first(draft, target):
            # A second notify for the same mail runs between write and rename.
            if not retried:
                retried.append(True)
                claude_bridge.wake(state, sid, 1, 20.0)
            return replace(draft, target)

        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / "fleets" / "trial"
            with patch.object(Path, "replace", retry_first):
                claude_bridge.wake(state, sid, 1, 10.0)
            folder, _ = claude_bridge.paths(state, sid)
            self.assertEqual([p.name for p in folder.iterdir()], ["later-1"])

    @patch.dict(os.environ, REX_BLOCK="block:root")
    @patch("fleet.shutil.which", return_value="/bin/claude")
    @patch("fleet.cmd")
    @patch("claude_bridge.has_history", return_value=True)
    @patch("fleet.api", side_effect=AssertionError("unexpected OpenCode call"))
    def test_native_claude_manager_and_worker(self, api, history, cmd, which):
        cmd.side_effect = [
            [],
            {"block_ids": ["b1"]},
            [],
            {"block_ids": ["b2"]},
            [],
            {"block_ids": ["b3"]},
        ]
        fleet.claude_start("opus", ".")
        args = cmd.call_args.args
        settings = json.loads(args[args.index("--settings") + 1])
        self.assertIn("UserPromptSubmit", settings["hooks"])
        manager = cmd.call_args.args
        self.assertIn("--session-id", manager)
        prompt = manager[manager.index("--append-system-prompt") + 1]
        self.assertIn("all open questions together", prompt)
        self.assertRegex(prompt, "partial answer.*restarts at 1")
        self.assertIn("**✅ Nothing needed from you**", prompt)
        self.assertRegex(prompt, "above those.*the line that the workers command prints.*wait TICKET REASON")
        self.assertRegex(prompt, "At your computer.*From your phone")
        self.assertRegex(prompt, "manager checklist that status names.*Only the person can park or abandon.*failed, not run and skipped")
        self.assertIn("A worker's script that reports progress mails its own ticket", prompt)
        self.assertRegex(
            prompt,
            "send fleet:NAME.*Workers can't.*never an order.*or an approval.*"
            "keeps private project details.*tells the person what it sent and received",
        )
        fleet.me = fleet.worker("coordinator")["sid"]
        fleet.spawn("app-2", "sonnet", ".")
        worker = cmd.call_args.args
        self.assertIn("release-6:app-2", worker)
        with patch("claude_bridge.wake") as wake:
            fleet.send("app-2", "private")
            wake.assert_called_once_with(fleet.state, fleet.worker("app-2")["sid"], 1, None)
        history.return_value = False
        fleet.attach("app-2")
        self.assertIn("--session-id", cmd.call_args.args)
        history.return_value = True
        cmd.side_effect = [[], {"block_ids": ["b3"]}]
        fleet.attach("app-2")
        self.assertIn("--resume", cmd.call_args.args)
        self.assertIn(fleet.worker("app-2")["sid"][7:], cmd.call_args.args)
        with patch.object(fleet, 'me', fleet.worker('app-2')['sid']), patch.dict(os.environ, REX_BLOCK='b3'):
            with fleet.db:
                fleet.db.execute('UPDATE messages SET opened=CURRENT_TIMESTAMP WHERE recipient=?',(fleet.me,))
            fleet.pre_closed()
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
        self.assertIn("--fleet release-6 read`", notice["text"])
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
        with patch.object(fleet, 'me', sid), patch.dict(os.environ, REX_BLOCK='block:pi'):
            fleet.pre_closed()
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

    def test_claude_hook_holds_later_mail(self):
        sid = "claude_" + str(uuid.uuid4())

        def run(state, event="Stop"):
            out, err = io.StringIO(), io.StringIO()
            code = None
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    claude_bridge.hook(
                        state, sid, {"session_id": sid[7:], "hook_event_name": event}
                    )
                except SystemExit as exit:
                    code = exit.code
            return code, out.getvalue() + err.getvalue()

        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(claude_bridge, "quiet", 0.01),
        ):
            state = Path(temp) / "fleets" / "trial"
            folder, address = claude_bridge.paths(state, sid)
            # Not due: the listener keeps waiting.
            claude_bridge.wake(state, sid, 1, time.time() + 60)
            stop = threading.Timer(0.3, claude_bridge.signal_hook, (address, b"quit"))
            stop.start()
            self.assertEqual(run(state), (None, ""))
            # The next turn gets it, once.
            code, text = run(state, "UserPromptSubmit")
            self.assertIsNone(code)
            self.assertIn("held agent mail: 1.", text)
            self.assertEqual(run(state, "UserPromptSubmit"), (None, ""))
            # Other mail takes it along.
            claude_bridge.wake(state, sid, 2, time.time() + 60)
            claude_bridge.wake(state, sid, 3)
            code, text = run(state)
            self.assertEqual(code, 2)
            self.assertIn("agent mail: 2, 3.", text)
            # The time limit wakes it, also after a restart.
            claude_bridge.wake(state, sid, 4, time.time() + 0.2)
            code, text = run(state, "SessionStart")
            self.assertEqual(code, 2)
            self.assertIn("agent mail: 4.", text)
            # Read mail is forgotten.
            claude_bridge.wake(state, sid, 5, time.time() + 60)
            claude_bridge.forget(state, sid, 5)
            self.assertEqual(run(state, "UserPromptSubmit"), (None, ""))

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
        fleet.assign("app-1", "Private brief")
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
        with patch.object(fleet, 'me', sid), patch.dict(os.environ, REX_BLOCK='block:worker'):
            fleet.pre_closed()
        fleet.manage("close", "app-1")
        fleet.attach("app-1")
        self.assertEqual(launch.call_args.args[1]["model"], "vendor/new")
        self.assertEqual(fleet.worker("app-1")["sid"], sid)
        with self.assertRaises(SystemExit):
            fleet.handover("ses_other")
