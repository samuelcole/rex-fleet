# SPDX-License-Identifier: Apache-2.0
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

import check


class CheckTest(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        state = Path(home.name) / ".local/share/rex-fleet/fleets/demo"
        state.mkdir(parents=True)
        self.database = state / "fleet.sqlite3"
        self.db = sqlite3.connect(self.database)
        self.addCleanup(self.db.close)
        self.db.executescript(check.fleet.schema)
        self.sid = "pi_" + str(uuid.uuid4())
        with self.db:
            self.db.executemany(
                "INSERT INTO workers VALUES(?,?,?,?)",
                [
                    ("coordinator", "pi_manager", None, "one"),
                    ("build", self.sid, "pi_manager", "two"),
                    ("other", "pi_other", "pi_manager", "three"),
                ],
            )
        self.env = {
            "HOME": home.name,
            "REX_FLEET": "demo",
            "REX_FLEET_PI_SESSION": self.sid,
        }

    def invoke(self, script):
        return subprocess.run(
            [
                sys.executable,
                check.__file__,
                sys.executable,
                "-c",
                script,
                str(self.database),
            ],
            check=False,
            env=self.env,
            start_new_session=True,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def mail(self):
        return self.db.execute("SELECT sender,recipient,body FROM messages").fetchall()

    def test_offline_after_shift(self):
        result = self.invoke("""
import sqlite3, sys
with sqlite3.connect(sys.argv[1]) as db:
    db.execute("UPDATE workers SET sid='pi_next' WHERE name='coordinator'")
    db.execute("UPDATE workers SET manager='pi_next' WHERE name!='coordinator'")
print('private log')
sys.exit(7)
""")
        self.assertEqual(result.returncode, 7, result.stderr)
        self.assertIn("Wake unconfirmed", result.stderr)  # no Pi socket
        self.assertIn("private log", result.stdout)
        [(sender, recipient, body)] = self.mail()
        self.assertEqual((sender, recipient), (self.sid, self.sid))
        self.assertEqual(
            body,
            "Background check exit: 7. Notification only; no approval. Do not reply or rerun automatically.",
        )

    def test_foreground_interrupt(self):
        result = self.invoke("""
import os, signal, sys
signal.signal(signal.SIGINT, lambda *_: sys.exit(9))
os.killpg(os.getpgrp(), signal.SIGINT)
""")
        self.assertEqual(result.returncode, 9, result.stderr)
        self.assertIn("exit: 9", self.mail()[0][2])

    def test_parked_during_check(self):
        result = self.invoke("""
import sqlite3, sys
with sqlite3.connect(sys.argv[1]) as db:
    db.execute("UPDATE workers SET block=NULL WHERE name='build'")
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("no wake sent", result.stderr)
        self.assertEqual(self.mail(), [])

    def test_coordinator_rejected_before_launch(self):
        self.env["REX_FLEET_PI_SESSION"] = "pi_manager"
        result = self.invoke("print('started')")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("started", result.stdout)
        self.assertEqual(self.mail(), [])
