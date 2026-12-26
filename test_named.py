# SPDX-License-Identifier: Apache-2.0
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fleet


class NamedTests(unittest.TestCase):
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

    @patch.dict(os.environ, REX_BLOCK="block:root")
    @patch("fleet.shutil.which", return_value="/bin/pi")
    @patch(
        "pi_bridge.launch", side_effect=["block:manager", "block:worker", "block:again"]
    )
    @patch("fleet.pi_call")
    @patch("fleet.api", side_effect=AssertionError("unexpected OpenCode call"))
    def test_pi_lifecycle(self, api, call, launch, which):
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
            fleet.send("coordinator", "Hi")
            self.assertEqual(
                call.call_args.args, (fleet.worker("coordinator")["sid"], "notice")
            )
            with self.assertRaises(SystemExit):
                fleet.spawn("app-2", "vendor/worker", ".")
        call.return_value = "vendor/new"
        fleet.manage("switch", "app-1", "vendor/new")
        fleet.manage("close", "app-1")
        fleet.attach("app-1")
        self.assertEqual(launch.call_args.args[1]["model"], "vendor/new")
        self.assertEqual(fleet.worker("app-1")["sid"], sid)
        with self.assertRaises(SystemExit):
            fleet.handover("ses_other")
