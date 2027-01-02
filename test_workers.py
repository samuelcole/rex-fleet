# SPDX-License-Identifier: Apache-2.0
"""The workers line, with faked harnesses and real transcripts and processes."""

import contextlib
import io
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import fleet
import workers

boss = "pi_" + str(uuid.UUID(int=99))
pi = ["pi_" + str(uuid.UUID(int=n)) for n in range(6)]
claude = ["claude_" + str(uuid.UUID(int=n)) for n in range(6)]

tab_gone = workers.tab_gone


def stamp(at):
    return datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")


def prompt(at):
    return {"type": "custom_message", "timestamp": stamp(at), "customType": "rex-fleet"}


def calls(*ids):
    content = [{"type": "toolCall", "id": i} for i in ids]
    return {"type": "message", "id": "e", "message": {"role": "assistant", "content": content}}


def result(number):
    return {"type": "message", "message": {"role": "toolResult", "toolCallId": number}}


def claude_call(reply, number):
    content = [{"type": "tool_use", "id": number}]
    return {"type": "assistant", "message": {"id": reply, "role": "assistant", "content": content}}


def claude_end():
    return {"type": "assistant", "message": {"id": "end", "role": "assistant",
            "content": [{"type": "text"}], "stop_reason": "end_turn"}}


turn_ended = {"type": "system", "subtype": "turn_duration"}


def claude_result(number):
    content = [{"type": "tool_result", "tool_use_id": number}]
    return {"type": "user", "message": {"role": "user", "content": content}}


class Workers(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        (self.home / "sessions").mkdir()
        (self.home / "projects/app").mkdir(parents=True)
        stack.enter_context(patch.dict(os.environ, CLAUDE_CONFIG_DIR=str(self.home)))
        self.db = sqlite3.connect(":memory:")
        stack.callback(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(fleet.schema)
        self.db.execute("INSERT INTO workers VALUES('coordinator',?,NULL,'b')", (boss,))
        self.db.commit()
        stack.enter_context(
            patch.multiple(fleet, db=self.db, state=self.home, me=boss, fleet_name="demo", create=True)
        )
        self.busy = {}
        stack.enter_context(patch("fleet.pi_call", side_effect=self.pi_call))
        self.cmd = stack.enter_context(patch("fleet.cmd", return_value=[]))
        self.api = stack.enter_context(patch("fleet.api"))
        self.jobs = stack.enter_context(patch("workers.jobs", return_value={}))
        self.gone = stack.enter_context(patch("workers.tab_gone", return_value=True))

    def pi_call(self, sid, action):
        state = self.busy[sid]
        if isinstance(state, Exception):
            raise state
        return {"idle": not state, "model": "p/m"}

    def add(self, name, sid, busy=False, log=()):
        self.busy[sid] = busy
        with self.db:
            self.db.execute("INSERT INTO workers VALUES(?,?,?,?)", (name, sid, boss, "b:" + name))
        self.log(sid, log)

    def log(self, sid, entries):
        token = sid.partition("_")[2]
        path = (
            self.home / "projects/app" / f"{token}.jsonl"
            if fleet.is_claude(sid)
            else self.home / "sessions" / f"2027_{token}.jsonl"
        )
        if entries:
            path.write_text("\n".join(map(json.dumps, entries)) + "\n")

    def show(self, **options):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fleet.show_workers(**options)
        return out.getvalue()

    def wait(self, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            workers.wait(fleet, *args)

    def test_empty_fleet(self):
        self.assertRegex(
            self.show(),
            r"^\*\*🦎 Workers\*\* \(\d{1,2}:\d\d [AP]M\)\n- \*\*Thinking 0\*\*\n- \*\*Computing 0\*\*\n"
            r"- \*\*Blocked 0\*\*\n- \*\*Idle 0\*\*\n$",
        )

    def test_pi_thinking_and_computing(self):
        self.add("app-1", pi[1], True, [prompt(1), calls("a", "b"), result("a")])
        self.add("app-2", pi[2], True, [prompt(1), calls("a", "b"), result("a"), result("b")])
        self.add("app-3", pi[3], True)  # Just opened: no file before its first reply.
        self.add("app-4", pi[4], True, [calls("lost"), prompt(1)])  # An aborted call.
        text = self.show()
        self.assertIn("**Computing 1:** app-1\n", text)
        self.assertIn("**Thinking 3:** app-2, app-3, app-4\n", text)
        self.assertNotIn("Unknown", text)

    def test_claude_states(self):
        logs = {
            1: [claude_call("m", "a"), claude_call("m", "b"), claude_result("b")],
            2: [claude_call("m", "a"), claude_result("a")],
            3: [claude_call("old", "x"), claude_call("new", "a"), claude_result("a")],
        }
        for n, log in logs.items():
            self.add(f"app-{n}", claude[n], log=log)
            copy = {"type": "api-request-blob", "message": {"role": "user", "content": []}}
            self.log(claude[n], [*log, copy])
        self.add("app-4", claude[4])
        self.add("app-5", claude[5])
        states = dict(zip(range(1, 6), ("busy", "busy", "busy", "waiting", "new-word")))
        self.cmd.return_value = [
            {"sessionId": claude[n][7:], "status": state} for n, state in states.items()
        ]
        self.gone.return_value = False
        text = self.show()
        self.assertIn("**Computing 1:** app-1\n", text)
        self.assertIn("**Thinking 2:** app-2, app-3\n", text)
        self.assertIn("  - **You:** app-4 (a prompt in its tab)\n", text)
        self.assertIn("**Unknown 1:** app-5", text)
        self.assertEqual(self.cmd.call_count, 1)

    def test_opencode(self):
        for n in range(1, 5):
            self.add(f"app-{n}", f"ses_{n}")
        self.gone.return_value = False

        def api(path):
            if path == "/active":
                return {"ses_1": {}, "ses_2": {}, "ses_3": {}}
            if path == "/ses_3/permission":
                return [{"id": "p"}]
            if "type=assistant" in path:
                status = "running" if "ses_1" in path else "completed"
                return [{"content": [{"type": "tool", "state": {"status": status}}]}]
            if "type=user" in path:
                return [{"time": {"created": 5000}}]
            return []

        self.api.side_effect = api
        self.wait("app-4", "app-1")
        text = self.show()
        self.assertIn("**Computing 1:** app-1\n", text)
        self.assertIn("**Thinking 1:** app-2\n", text)
        self.assertIn("**You:** app-3", text)
        self.assertIn("**app-1:** app-4\n", text)
        self.api.side_effect = ValueError
        self.assertIn("**Unknown 4:**", self.show())

    def test_unreadable_is_unknown_and_closed_is_left_out(self):
        self.add("app-1", pi[1], TimeoutError())
        self.add("app-2", pi[2], ConnectionRefusedError())
        self.assertNotIn("app-", self.show())
        self.gone.return_value = False
        text = self.show()
        self.assertIn("**Idle 0**", text)
        self.assertIn(
            "**Unknown 2:** app-1 (can't read it), app-2 (its session isn't answering)", text
        )
        with self.db:
            self.db.execute("UPDATE workers SET block=NULL")
        self.assertNotIn("app-", self.show())

    def test_tab_gone_needs_rex_to_say_so(self):
        for code, error, gone in ((3, "block not found", True), (1, "no server", False), (0, "", False)):
            done = subprocess.CompletedProcess([], code, "", error)
            with patch("workers.subprocess.run", return_value=done):
                self.assertIs(tab_gone("b", {}), gone)
        shared = {}
        with patch("workers.subprocess.run", side_effect=subprocess.TimeoutExpired("rex", 1)) as run:
            self.assertFalse(tab_gone("b", shared))
            self.assertFalse(tab_gone("c", shared))
        run.assert_called_once()  # One hang, not one for each worker.

    def test_reasons_group_with_the_person_first(self):
        for n, reason in enumerate(("app-9", "You: the sidebar", "app-9", "You"), 1):
            self.add(f"app-{n}", pi[n], log=[prompt(1)])
            self.wait(f"app-{n}", reason)
        self.assertIn(
            "- **Blocked 4:**\n  - **You:** app-2 (the sidebar), app-4\n"
            "  - **app-9:** app-1, app-3\n- **Idle 0**", self.show(),
        )
        self.wait("app-4", "release build", True)
        self.assertIn("**Computing 1:** app-4 (release build)", self.show())
        self.wait("app-4")
        self.assertIn("**Idle 1:** app-4 (no reason recorded)", self.show())

    def test_reason_lapses(self):
        now = time.time()
        self.add("app-1", pi[1], log=[prompt(now - 60), calls("a"), result("a")])
        self.wait("app-1", "You")
        self.assertIn("**You:** app-1", self.show())
        self.busy[pi[1]] = True  # It started again.
        self.assertIn("**Blocked 0**", self.show())
        self.busy[pi[1]] = False  # It finished that work too.
        self.log(pi[1], [prompt(now + 60), calls("b"), result("b")])
        self.assertIn("**Idle 1:** app-1 (no reason recorded)", self.show())
        self.log(pi[1], [prompt(now - 60)])
        with self.db:  # Closed and opened again in another tab.
            self.db.execute("UPDATE workers SET block='new' WHERE name='app-1'")
        self.assertIn("**Blocked 0**", self.show())

    def mail(self, sid, later=None, opened=None, age=0):
        with self.db:
            number = self.db.execute(
                "INSERT INTO messages(sender,recipient,body,created,opened) "
                "VALUES(?,?,'x',datetime('now',?),?)", (boss, sid, f"-{age} seconds", opened),
            ).lastrowid
            if later is not None:
                self.db.execute("INSERT INTO later VALUES(?,?)", (number, time.time() + later))
        return number

    def test_mail_since_the_reason_makes_it_lapse(self):
        self.add("app-1", claude[1], log=[claude_end(), turn_ended])
        self.cmd.return_value = [{"sessionId": claude[1][7:], "status": "idle"}]
        self.mail(claude[1], opened="then")
        self.wait("app-1", "You")
        self.assertIn("**You:** app-1", self.show())
        number = self.mail(claude[1], later=300)  # Held, so it hasn't arrived.
        self.assertIn("**You:** app-1", self.show())
        with self.db:
            self.db.execute("UPDATE messages SET opened='now' WHERE id=?", (number,))
        self.assertIn("**Idle 1:** app-1 (no reason recorded)", self.show())
        self.wait("app-1", "You")
        number = self.mail(claude[1])
        self.assertIn("**Thinking 1:** app-1 (mail on its way)", self.show())
        with self.db:
            self.db.execute("UPDATE messages SET created='2020-01-01' WHERE id=?", (number,))
        self.assertIn("**Idle 1:** app-1 (unread mail)", self.show())

    def test_claude_prompt_during_a_turn(self):
        self.add("app-1", claude[1])
        self.cmd.return_value = [{"sessionId": claude[1][7:], "status": "idle"}]
        self.wait("app-1", "You")
        queued = {
            "type": "attachment", "attachment": {"type": "queued_command"},
            "timestamp": stamp(time.time() + 60),
        }
        self.log(claude[1], [claude_call("m", "a"), claude_result("a"), queued, claude_end(), turn_ended])
        self.assertIn("**Idle 1:** app-1 (no reason recorded)", self.show())

    def test_claude_busy_after_its_turn(self):
        self.cmd.return_value = [{"sessionId": claude[1][7:], "status": "busy"}]
        for log in ([claude_end(), turn_ended], [claude_end()], [claude_call("m", "a"), turn_ended]):
            with self.subTest(log=log), self.db:
                self.db.execute("DELETE FROM workers WHERE name='app-1'")
            self.add("app-1", claude[1], log=log)
            self.jobs.return_value = {claude[1]: (True, "make")}
            self.assertIn("**Computing 1:** app-1 (make)", self.show())
            self.jobs.return_value = {claude[1]: (False, "vite")}
            self.assertIn("**Idle 1:** app-1 (vite still running)", self.show())
            self.wait("app-1", "You: pick a colour")
            self.assertIn("**You:** app-1 (pick a colour)", self.show())
            self.wait("app-1")
            self.jobs.return_value = {}
            self.assertIn("**Thinking 1:** app-1\n", self.show())
        self.log(claude[1], [claude_end(), turn_ended, claude_call("n", "b")])
        self.jobs.return_value = {claude[1]: (False, "vite")}
        self.assertIn("**Computing 1:** app-1\n", self.show())

    def test_a_failed_list_is_not_repeated(self):
        for n in range(1, 4):
            self.add(f"app-{n}", claude[n])
            self.add(f"web-{n}", f"ses_{n}")
        self.gone.return_value = False
        self.cmd.side_effect = subprocess.TimeoutExpired("claude", 20)
        self.api.side_effect = subprocess.TimeoutExpired("opencode", 20)
        self.assertIn("**Unknown 6:**", self.show())
        self.assertEqual((self.cmd.call_count, self.api.call_count), (1, 1))

    def test_reasons_stay_plain(self):
        self.add("app-1", pi[1])
        for bad in (": x", "**x**", "[a](b)", "`x`", "<b>", "# x"):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                self.wait("app-1", bad)
        for given, shown in (("you: a", "**You:** app-1 (a)"), ("You:b", "**You:** app-1 (b)"), ("YOU:", "**You:** app-1\n"), ("young", "**young:**")):
            self.wait("app-1", given)
            self.assertIn(shown, self.show())

    def test_finishing_the_turn_keeps_the_reason(self):
        self.add("app-1", pi[1], log=[prompt(time.time() - 60)])
        self.wait("app-1", "You")
        late = {**calls(), "timestamp": stamp(time.time() + 60)}
        self.log(pi[1], [prompt(time.time() - 60), late])
        self.assertIn("**You:** app-1", self.show())

    def test_background_jobs(self):
        self.add("app-1", pi[1])
        self.add("app-2", pi[2])
        self.add("app-3", pi[3])
        self.jobs.return_value = {pi[1]: (True, "ctest"), pi[2]: (False, "vite"), pi[3]: (True, "x")}
        self.wait("app-3", "You")
        text = self.show()
        self.assertIn("**Computing 1:** app-1 (ctest)", text)
        self.assertIn("**Idle 1:** app-2 (vite still running)", text)
        self.assertIn("**You:** app-3", text)
        self.jobs.side_effect = OSError
        self.assertIn("app-1 (can't check for background jobs)", self.show())

    def test_ready_to_close(self):
        self.add("app-1", pi[1])
        with self.db:
            self.db.execute("INSERT INTO preclosed VALUES(?,'b:app-1')", (pi[1],))
        self.assertIn("**Idle 1:** app-1 (ready to close)", self.show())

    def test_emoji_and_short_names(self):
        self.add("app-1", pi[1])
        self.add("review-1", pi[2])
        text = self.show(emoji="🤖", short="APP")
        self.assertTrue(text.startswith("**🤖 Workers** ("))
        self.assertIn("**Idle 2:** 1 (no reason recorded), review-1 (", text)
        self.assertEqual(text, self.show())
        for bad in ({"emoji": ""}, {"emoji": "x"}, {"emoji": "🤖\n"}, {"short": "a-b"}):
            with self.subTest(bad=bad), self.assertRaises(SystemExit):
                self.show(**bad)
        self.assertIn("app-1", self.show(short=""))

    def test_only_the_coordinator_changes_it(self):
        self.add("app-1", pi[1])
        for name, reason in (("coordinator", "x"), ("app-1", "x" * 81), ("app-1", "a\nb")):
            with self.subTest(name=name), self.assertRaises(SystemExit):
                self.wait(name, reason)
        for me in (pi[1], None):
            with patch.object(fleet, "me", me):
                self.show()  # Anyone can look.
                with self.assertRaises(SystemExit):
                    self.show(emoji="🤖")
                with self.assertRaises(SystemExit):
                    self.wait("app-1", "x")

    def test_cli_works_from_a_plain_shell_and_another_fleet(self):
        folder = self.home / ".local/share/rex-fleet/fleets/demo"
        folder.mkdir(parents=True)
        with contextlib.closing(sqlite3.connect(folder / "fleet.sqlite3")) as db:
            db.executescript(fleet.schema)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("REX_FLEET", "OPENCODE"))}
        env["HOME"] = str(self.home)
        for extra in ({}, {"REX_FLEET": "other", "REX_FLEET_PI_SESSION": pi[1]}):
            run = subprocess.run(
                [sys.executable, fleet.here, "--fleet", "demo", "workers"],
                env={**env, **extra}, capture_output=True, text=True, check=False, timeout=30,
            )
            self.assertIn("**🦎 Workers**", run.stdout, run.stderr)


class Jobs(unittest.TestCase):
    def found(self, rows, leaders, ports=()):
        text = "".join(f"{p} {q} {c} REX_FLEET_PI_SESSION={o} A=b\n" for p, q, c, o in rows)
        runs = [
            subprocess.CompletedProcess([], 0, text, ""),
            subprocess.CompletedProcess([], 0, "".join(f"p{p}\n" for p in ports), ""),
        ]
        with patch("workers.subprocess.run", side_effect=runs), patch(
            "workers.os.getsid", side_effect=leaders.get
        ):
            return workers.jobs()

    def test_job_helper_and_server(self):
        rows = [
            (10, 5, "mcp-server", pi[0]),  # Its leader, itself, still runs under the harness.
            (21, 1, "bash /x/build.sh --token=secret", pi[1]),
            (31, 1, "node /x/vite", pi[2]),
            (35, 1, "python3 /x/claude_bridge.py /state", pi[5]),  # Fleet's own hook.
            (40, 1, "/opt/gateway", pi[3]),  # Detached itself: could be either.
        ]
        found = self.found(rows, {10: 10, 21: 20, 31: 30, 35: 34, 40: 40}, ports=[31])
        self.assertEqual(
            found,
            {pi[1]: (True, "build.sh"), pi[2]: (False, "vite"), pi[3]: (False, "gateway")},
        )

    def test_claude_background_command_keeps_its_shell(self):
        text = (
            "50 5 /bin/zsh -c source /h/.claude/shell-snapshots/snapshot-zsh-1.sh && make\n"
            f"51 50 make REX_FLEET_CLAUDE_SESSION={claude[0]} A=b\n"
        )
        runs = [subprocess.CompletedProcess([], 0, t, "") for t in (text, "")]
        with patch("workers.subprocess.run", side_effect=runs), patch(
            "workers.os.getsid", return_value=50
        ):
            self.assertEqual(workers.jobs(), {claude[0]: (True, "make")})

    def test_no_arguments_or_environment_in_names(self):
        for command, name in (
            ("bash TOKEN=secret", "bash"), ("python3 -c secret", "python3"),
            ("/a/b/$(x)", "a process"), ("", "a process"),
            ("python3 sk-live-abc", "python3"), ("node https://u:p@x/key", "node"),
            ("node build.mjs", "build.mjs"), ("bash bin/build", "build"), ("sh /x", "x"),
        ):
            self.assertEqual(workers.process_name(command), name)

    def test_real_process_left_by_a_shell(self):
        env = {**os.environ, "REX_FLEET_PI_SESSION": pi[4]}
        code = f"'{sys.executable}' -c 'import time; time.sleep(60)' >/dev/null 2>&1 & echo $!"
        shell = subprocess.run(
            ["sh", "-c", code], env=env, start_new_session=True,
            capture_output=True, text=True, check=True, timeout=20,
        )
        self.addCleanup(os.kill, int(shell.stdout), signal.SIGKILL)
        time.sleep(0.5)
        with patch("workers.listening", return_value=set()):
            self.assertTrue(workers.jobs()[pi[4]][0])
        with patch("workers.listening", return_value=None):
            self.assertFalse(workers.jobs()[pi[4]][0])


class Transcript(unittest.TestCase):
    def test_reads_backwards_over_chunks_and_a_half_written_line(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp, "log")
            big = [{"n": n, "pad": "é" * 400_000} for n in range(5)]
            path.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in big) + '\n{"n": 9')
            self.assertEqual([e["n"] for e in workers.backwards(path)], [4, 3, 2, 1, 0])


if __name__ == "__main__":
    unittest.main()
