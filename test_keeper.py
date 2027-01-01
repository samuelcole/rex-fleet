# SPDX-License-Identifier: Apache-2.0
"""Real processes, in a temporary home. Rex and the harnesses are stand-ins."""

import contextlib
import io
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import fleet
import keeper

here = Path(__file__).resolve().parent
# Runs keeper.py's own code with shorter waits.
quick = """import sys; sys.path.insert(0, sys.argv.pop(1)); import keeper
keeper.tick, keeper.pause, keeper.settle = 0.2, 0.5, 5
keeper.main(sys.argv[1], "keep")"""
# Like ssh, drops the files it inherits. Its child does too, and ignores SIGTERM.
closed = """import os, signal, subprocess, sys, time
os.closerange(3, 99)
code = "import signal, time; signal.signal(15, signal.SIG_IGN); print(1, flush=True); time.sleep(60)"
child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE)
child.stdout.readline()
with open(sys.argv[1], "a") as out:
    print(os.getpid(), os.getenv("REX_FLEET_PI_SESSION"), child.pid, file=out)
time.sleep(60)"""
# Stands in for a full disk: once asked, this process can't write to files.
full = """import resource, signal
signal.signal(signal.SIGUSR1, lambda *_: resource.setrlimit(
    resource.RLIMIT_FSIZE, (0, resource.RLIM_INFINITY)))
"""
note = 'echo "$$ $REX_FLEET_PI_SESSION$REX_FLEET_CLAUDE_SESSION" >> "$0"; '


class KeeperTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="rk", dir="/tmp")).resolve()
        self.addCleanup(shutil.rmtree, self.home)
        self.state = self.home / ".local/share/rex-fleet/fleets/t"
        self.state.mkdir(parents=True)
        self.db = sqlite3.connect(self.state / "fleet.sqlite3")
        self.addCleanup(self.db.close)
        self.db.executescript(
            fleet.schema
            + """INSERT INTO workers VALUES('coordinator','pi_main',NULL,'a');
            INSERT INTO workers VALUES('job-1','pi_one','pi_main','b');
            INSERT INTO workers VALUES('job-2','pi_two','pi_main',NULL);"""
        )
        env = {k: v for k, v in os.environ.items() if not k.startswith("REX")}
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, {**env, "HOME": str(self.home)}, clear=True).start()
        patch.multiple(
            fleet, state=self.state, fleet_name="t", me=None, create=True
        ).start()
        patch.multiple(keeper, grace=0.5, patience=1).start()
        self.runs = self.home / "runs"
        self.write(watchers={"loop": self.loop()})
        self.addCleanup(self.stop)

    def loop(self, then="sleep 60"):
        return ["sh", "-c", note + then, str(self.runs)]

    def write(self, **settings):
        path = self.state / "start.json"
        path.write_text(json.dumps(settings))
        path.chmod(0o600)

    def spawn(self, extra=""):
        with (self.state / "keeper.log").open("a") as log:
            process = subprocess.Popen(
                [sys.executable, "-c", extra + quick, str(here), "t"],
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
        self.addCleanup(process.wait, 30)
        self.addCleanup(process.kill)
        return process

    def stop(self):
        with contextlib.redirect_stdout(io.StringIO()):
            keeper.stop()

    def started(self):
        """The pid and coordinator of each run of the watcher so far."""
        if not self.runs.exists():
            return []
        return [line.split() for line in self.runs.read_text().splitlines()]

    def until(self, check):
        self.assertTrue(
            keeper.wait_until(check, 15), (self.state / "keeper.log").read_text()
        )

    def alive(self, pid):
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return False
        return True

    def test_restarts_a_stopped_watcher_and_stops_cleanly(self):
        process = self.spawn()
        self.until(lambda: len(self.started()) == 1)
        first = int(self.started()[0][0])
        os.kill(first, signal.SIGKILL)  # leaves its sleep, which holds the lock
        self.until(lambda: len(self.started()) == 2)
        second = self.started()[1]
        self.assertEqual(second[1], "pi_main")
        self.stop()
        self.assertEqual(process.wait(10), 0)
        self.assertFalse(self.alive(second[0]))
        with self.assertRaises(ProcessLookupError):
            os.killpg(first, 0)

    def test_a_second_keeper_starts_nothing(self):
        self.spawn()
        self.until(self.started)
        self.assertEqual(self.spawn().wait(15), 0)
        self.assertEqual(len(self.started()), 1)

    def test_a_killed_keeper_leaves_no_duplicate(self):
        process = self.spawn()
        self.until(self.started)
        process.kill()
        process.wait()
        orphan = self.started()[0][0]
        self.assertTrue(self.alive(orphan))
        self.spawn()
        self.until(lambda: len(self.started()) == 2)
        self.until(lambda: not self.alive(orphan))

    def test_a_watcher_that_drops_inherited_files(self):
        self.write(watchers={"loop": [sys.executable, "-c", closed, str(self.runs)]})
        process = self.spawn()
        self.until(self.started)
        self.run_main("watchers")
        self.assertIn("Watcher loop: running", self.out.getvalue())
        # Its child outlives it, and mustn't outlive the restart.
        os.kill(int(self.started()[0][0]), signal.SIGKILL)
        self.until(lambda: len(self.started()) == 2)
        self.assertFalse(self.alive(self.started()[0][2]))
        with self.db:
            self.db.execute("UPDATE workers SET sid='pi_new' WHERE manager IS NULL")
        self.until(lambda: len(self.started()) == 3)
        self.assertEqual(self.started()[2][1], "pi_new")
        time.sleep(0.5)  # the keeper notes its child
        process.kill()
        process.wait()
        again = self.spawn()
        self.until(lambda: len(self.started()) == 4)
        self.stop()
        self.assertEqual(again.wait(10), 0)
        for leader, _, child in self.started():
            self.assertFalse(self.alive(leader))
            self.assertFalse(self.alive(child))

    def test_an_orphan_no_longer_in_the_settings_is_stopped(self):
        process = self.spawn()
        self.until(self.started)
        time.sleep(0.5)
        process.kill()
        process.wait()
        self.write()
        self.spawn()
        self.until(lambda: not self.alive(self.started()[0][0]))

    def test_a_full_disk_stops_nothing(self):
        process = self.spawn(full)
        self.until(self.started)
        process.send_signal(signal.SIGUSR1)
        odd = f"61.{os.getpid()}"
        time.sleep(0.5)
        self.write(watchers={"loop": self.loop(), "new": ["sleep", odd]})
        find = ["pgrep", "-f", f"sleep {odd}"]
        self.until(lambda: subprocess.run(find, check=False, capture_output=True).returncode == 0)
        (self.state / "start.json").write_text("{half")
        time.sleep(1)
        self.assertIsNone(process.poll())
        self.assertTrue(self.alive(self.started()[0][0]))
        self.assertEqual(len(self.started()), 1)
        # Started without a record, but the keeper still knows it.
        self.stop()
        self.assertEqual(process.wait(10), 0)
        self.assertNotEqual(subprocess.run(find, check=False).returncode, 0)

    def test_a_reused_number_is_left_alone(self):
        other = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        began = keeper.group(other.pid)[0][other.pid]
        for name in ("keeper", "watch-loop"):
            text = json.dumps([other.pid, [[other.pid, began - 60]]])
            keeper.record(name).write_text(text)
        self.run_main("watchers")
        self.assertIn("Watcher loop: NOT running", self.out.getvalue())
        with (self.state / "keeper.lock").open("a") as lock:
            keeper.fcntl.flock(lock, keeper.fcntl.LOCK_EX)
            with patch.object(keeper, "wait_until", side_effect=lambda check, _: check()):
                with self.assertRaisesRegex(SystemExit, "Can't tell which"):
                    self.run_main("watchers-stop")
        self.assertEqual(self.run_main("watchers-stop"), 0)
        self.assertIsNone(other.poll())
        # The same record with the right time is recognised.
        keeper.record("watch-loop").write_text(
            json.dumps([other.pid, [[other.pid, began]]])
        )
        self.assertEqual(self.run_main("watchers-stop"), 0)
        self.assertEqual(other.wait(5), -signal.SIGTERM)

    def ps(self, mode):
        """Make the keeper's ps fail, answer late or move every start time."""
        (self.home / "mode").write_text(mode)

    def fake_ps(self):
        tool = self.home / "ps"
        tool.write_text(f"""#!/bin/sh
case $(cat {self.home}/mode) in
  fail) exit 1;;
  late) sleep 2;;
  moved) export TZ=UTC-1;;
esac
exec /bin/ps "$@"
""")
        tool.chmod(0o755)
        os.environ["PATH"] = f"{self.home}:{os.environ['PATH']}"

    def test_trouble_with_ps_makes_no_second_copy(self):
        self.fake_ps()
        self.ps("fail")
        process = self.spawn()
        time.sleep(1.5)
        self.assertEqual(self.started(), [])
        self.ps("")
        self.until(lambda: len(self.started()) == 1)
        for count, mode in enumerate(("fail", "moved"), 2):
            self.ps(mode)
            with self.db:
                self.db.execute(
                    "UPDATE workers SET sid=? WHERE manager IS NULL", ("pi_" + mode,)
                )
            time.sleep(1)
            self.ps("" if mode == "fail" else mode)
            self.until(lambda count=count: len(self.started()) == count)
            self.assertIsNone(process.poll())
            self.assertFalse(self.alive(self.started()[-2][0]))
            self.assertEqual(self.started()[-1][1], "pi_" + mode)
        # Its own children can be stopped without ps.
        self.ps("fail")
        process.terminate()
        self.assertEqual(process.wait(20), 0)
        self.assertFalse(self.alive(self.started()[-1][0]))
        self.ps("")

    def test_a_watcher_runs_only_once_recorded(self):
        self.fake_ps()
        self.ps("late")
        process = self.spawn()
        find = ["pgrep", "-f", str(self.runs)]
        self.until(lambda: subprocess.run(find, check=False).returncode == 0)
        process.kill()
        process.wait()
        self.until(lambda: subprocess.run(find, check=False).returncode == 1)
        self.assertEqual(self.started(), [])
        self.ps("")

    def test_only_a_missing_tab_counts_as_closed(self):
        rex = self.home / "rex"
        path = f"{self.home}:{os.environ['PATH']}"
        for script, state in [
            ("echo 'Error: block target \"a\" not found' >&2; exit 3", "offline"),
            ("echo 'Error: no answer' >&2; exit 1", "unclear"),
            ("echo nonsense", "unclear"),
            ("""echo '{"child":null}'""", "offline"),
            ("""echo '{"child":{"name":"zsh"}}'""", "offline"),
            ("""echo '{"child":{"name":"node","argv0":"pi"}}'""", "unclear"),
        ]:
            rex.write_text(f"#!/bin/sh\n{script}\n")
            rex.chmod(0o755)
            with (
                self.subTest(script),
                patch.dict(os.environ, PATH=path),
                patch.object(keeper.sweep, "mode", return_value="offline"),
            ):
                row = {"sid": "pi_main", "block": "a"}
                self.assertEqual(keeper.presence(row).split()[0], state)

    def test_checks_run_as_the_coordinator_in_the_private_folder(self):
        self.write(checks={"where": ["sh", "-c", 'pwd; echo "$REX_FLEET_PI_SESSION"']})
        self.assertEqual(self.run_main("start"), 0)
        self.assertIn(f"where: {self.state}\npi_main", self.bodies()[0])

    def test_follows_a_shift_and_changed_settings(self):
        self.spawn()
        self.until(self.started)
        with self.db:
            self.db.execute("UPDATE workers SET sid='claude_new' WHERE manager IS NULL")
        self.until(lambda: len(self.started()) == 2)
        self.assertEqual(self.started()[1][1], "claude_new")
        self.assertFalse(self.alive(self.started()[0][0]))
        (self.state / "start.json").write_text("{half")
        time.sleep(1)
        self.assertTrue(self.alive(self.started()[1][0]))
        self.write()
        self.until(lambda: not self.alive(self.started()[1][0]))

    def test_a_pending_shift_starts_nothing(self):
        with self.db:
            self.db.execute(
                "INSERT INTO shifts(successor,predecessor,block,handoff) VALUES('pi_n','pi_main','c','{}')"
            )
        self.spawn()
        self.until(lambda: not keeper.free(self.state / "keeper.lock"))
        time.sleep(1)
        self.assertEqual(self.started(), [])

    def test_mails_once_when_a_watcher_keeps_failing(self):
        self.write(watchers={"loop": self.loop("exit 3"), "gone": ["/no/such/tool"]})
        self.spawn()

        def mail():
            return self.db.execute("SELECT body FROM messages ORDER BY id").fetchall()

        self.until(lambda: len(mail()) == 2)
        self.until(lambda: len(self.started()) > 5)
        self.assertEqual(len(mail()), 2)
        self.assertIn("keeps stopping (not approval)", mail()[0][0])

    def run_main(self, action, mode="idle"):
        def status(sid, act, **kwargs):
            if act == "status":
                if sid != "pi_main" or mode == "offline":
                    raise ConnectionRefusedError
                return {"idle": True, "model": "p/live"}

        self.out = io.StringIO()
        with (
            patch.object(fleet, "pi_call", side_effect=status),
            contextlib.redirect_stdout(self.out),
            contextlib.redirect_stderr(self.out),
        ):
            return keeper.main("t", action)

    def bodies(self):
        return [r[0] for r in self.db.execute("SELECT body FROM messages")]

    def test_start_twice_then_status_and_stop(self):
        watchlist = self.home / "active"
        watchlist.write_text("job-1 job-2 job-9")
        self.write(
            model="p/other",
            watchlist=str(watchlist),
            watchers={"loop": self.loop()},
            checks={"greeting": ["echo", "hello"], "broken": ["false"]},
        )
        self.assertEqual(self.run_main("watchers"), 1)
        self.assertIn("Keeper: NOT running", self.out.getvalue())
        self.assertEqual(self.run_main("start"), 1)
        [body] = self.bodies()
        for text in (
            "Startup checkup (not approval)",
            "WRONG, p/live instead of p/other",
            "Watcher loop: running",
            "Watcher sweep: running",
            "offline: job-1, job-2, job-9 (not in this fleet)",
            "Unread coordinator mail before this: 0",
            "greeting: hello",
            "broken: FAILED",
        ):
            self.assertIn(text, body)
        self.run_main("start")
        self.assertIn("no mail sent", self.out.getvalue())
        self.assertEqual(len(self.bodies()), 1)
        self.assertEqual(len(self.started()), 1)
        self.assertEqual(self.run_main("watchers"), 0)
        self.assertEqual(self.run_main("watchers-stop"), 0)
        self.assertEqual(self.run_main("watchers"), 1)

    def test_start_reports_a_watcher_that_fails_at_once(self):
        self.write(watchers={"loop": self.loop("exit 3")})
        self.assertEqual(self.run_main("start"), 1)
        self.assertIn("Watcher loop: NOT running", self.bodies()[0])

    def test_start_reopens_only_an_offline_coordinator(self):
        with (
            patch.object(keeper.doctor, "check_rex", return_value=True),
            patch.object(fleet, "pi_resume") as resume,
            patch.object(keeper, "tab", return_value={"name": "zsh"}) as tab,
        ):
            self.assertEqual(self.run_main("start", "offline"), 1)
            resume.assert_called_once_with(expected_sid="pi_main")
            # Pi collects held mail when it opens.
            self.assertEqual(
                self.db.execute("SELECT count(*) FROM later").fetchone()[0], 1
            )
            self.stop()  # so that the next start changes something
            self.run_main("start", "offline")
            self.assertEqual(len(self.bodies()), 1)  # one is waiting already
            resume.reset_mock()
            # Such as a trust prompt. A second tab would share its conversation.
            tab.return_value = {"name": "node", "argv0": "pi"}
            self.assertEqual(self.run_main("start", "offline"), 1)
            self.assertIn("open but not answering", self.out.getvalue())
            self.assertEqual(self.run_main("start"), 0)
            resume.assert_not_called()

    def test_start_reopens_claude_code(self):
        with self.db:
            self.db.execute("UPDATE workers SET sid='claude_m' WHERE manager IS NULL")
        with (
            patch.object(keeper.doctor, "check_rex", return_value=True),
            patch.object(keeper.sweep, "mode", side_effect=["offline", "idle"] + ["idle"] * 9),
            patch.object(fleet, "native_status", return_value={"model": None}),
            patch.object(keeper, "tab", return_value={}),
            patch.object(fleet, "claude_resume") as resume,
            patch("claude_bridge.wake") as wake,
        ):
            self.assertEqual(self.run_main("start"), 0)
        resume.assert_called_once_with(expected_sid="claude_m")
        wake.assert_called_once()

    def test_settings_must_be_private_and_plain(self):
        path = self.state / "start.json"
        for text in (
            "[]",
            "{",
            '{"extra": 1}',
            '{"watchers": {"a": "rm -rf x"}}',
            '{"watchers": {"a": []}}',
            '{"watchers": {"../a": ["x"]}}',
            '{"checks": {"a": [1]}}',
            '{"watchlist": "active"}',
            '{"watchlist": "/no/such/file"}',
        ):
            with self.subTest(text), self.assertRaises(ValueError):
                path.write_text(text)
                keeper.config()
        path.write_text("{}")
        self.assertEqual(keeper.config()["watchers"], {})
        path.chmod(0o620)
        with self.assertRaisesRegex(ValueError, "writable only by you"):
            keeper.config()
        path.unlink()
        (self.home / "project.json").write_text("{}")
        path.symlink_to(self.home / "project.json")
        with self.assertRaisesRegex(ValueError, "not a link"):
            keeper.config()
        path.unlink()
        with self.assertRaisesRegex(ValueError, "Create"):
            keeper.config()

    def test_only_the_coordinator_or_a_person_may_start_or_stop(self):
        os.environ.update(REX_FLEET="t", REX_FLEET_PI_SESSION="pi_one")
        for action in ("start", "watchers-stop"):
            with self.assertRaisesRegex(SystemExit, "Ask the coordinator"):
                self.run_main(action)
        os.environ["REX_FLEET"] = "other"
        with self.assertRaisesRegex(SystemExit, "Ask the coordinator"):
            self.run_main("watchers-stop")

    def test_the_commands_reach_it(self):
        result = subprocess.run(
            [sys.executable, str(here / "fleet.py"), "--fleet", "none", "start"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertIn("No fleet called none", result.stderr)
        self.assertEqual(result.returncode, 1)


if __name__ == "__main__":
    unittest.main()
