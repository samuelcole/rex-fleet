# SPDX-License-Identifier: Apache-2.0
"""What a new user meets first: errors, doctor and the example project."""

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fleet

here = Path(__file__).resolve().parent
solutions = {
    "app-1": (
        "filter",
        """globalThis.filterBooks = (books, query) => {
  const text = query.trim().toLowerCase();
  return books.filter(b => `${b.title}\\n${b.author}`.toLowerCase().includes(text));
};""",
    ),
    "app-2": (
        "sort",
        """const sortKey = { title: b => b.title.replace(/^(The|A) /, ""), author: b => b.author, year: b => b.year };
globalThis.sortBooks = (books, order) => {
  const key = sortKey[order];
  if (!key) return [...books];
  return [...books].sort((a, b) => key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0);
};
globalThis.defaultSort = "title";""",
    ),
    "app-3": (
        "keys",
        """globalThis.nextIndex = (key, index, count) => {
  if (!count) return -1;
  if (key === "Home") return 0;
  if (key === "End") return count - 1;
  if (key === "ArrowDown") return Math.min(index + 1, count - 1);
  if (key === "ArrowUp") return index < 0 ? count - 1 : Math.max(index - 1, 0);
  return index;
};""",
    ),
}


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        # A short path, because macOS limits the length of socket paths.
        self.home = Path(tempfile.mkdtemp(prefix="rf", dir="/tmp")).resolve()
        self.addCleanup(shutil.rmtree, self.home)
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.state = self.home / ".local/share/rex-fleet"

    def tool(self, name, script):
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)

    def fleet(self, *args, **env):
        return subprocess.run(
            [sys.executable, str(here / "fleet.py"), *map(str, args)],
            check=False,
            capture_output=True,
            text=True,
            env={"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", **env},
        )

    def test_failed_checks_leave_nothing_behind(self):
        self.tool("pi", "echo 'provider model context'; echo 'openai gpt-x 1M'")
        self.tool("claude", "exit 0")
        for args, env, message in [
            (["--fleet", "t", "pi-start", "openai/gpt-x", "."], {}, "Rex tab"),
            (["pi-start", "openai/gpt-x", "."], {"REX_BLOCK": "b"}, "Name the fleet"),
            (
                ["--fleet", "t", "pi-start", "gpt-x", "."],
                {"REX_BLOCK": "b"},
                "provider/model",
            ),
            (
                ["--fleet", "t", "pi-start", "openai/typo", "."],
                {"REX_BLOCK": "b"},
                "--list-models",
            ),
            (
                ["--fleet", "t", "pi-start", "openai/gpt-x", "/nope"],
                {"REX_BLOCK": "b"},
                "No such directory",
            ),
            (
                ["--fleet", "t", "claude-start", "a/opus", "."],
                {"REX_BLOCK": "b"},
                "without a provider",
            ),
            (["register", "coordinator"], {}, "pi-start or claude-start"),
            (["register", "bob"], {"OPENCODE_SESSION_ID": "ses_a"}, "only coordinator"),
            (["read"], {}, "inside a fleet session"),
            (["status"], {}, "no fleet called default"),
        ]:
            with self.subTest(args=args):
                result = self.fleet(*args, **env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertNotIn("usage:", result.stderr)
                self.assertFalse(self.state.exists())

    def test_a_start_that_never_opened_a_tab_can_be_repeated(self):
        self.tool("pi", "echo 'provider model context'; echo 'openai gpt-x 1M'")
        self.tool("rex", "echo 'no server' >&2; exit 1")
        start = ["--fleet", "t", "pi-start", "openai/gpt-x", "."]
        for _ in range(2):
            result = self.fleet(*start, REX_BLOCK="b")
            self.assertIn("run the same command again", result.stderr)
            self.assertIn("rex window new failed", result.stderr)
        self.assertIn("never opened", self.fleet("--fleet", "t", "status").stdout)
        # Once a tab has opened, the manager has history. Never replace it.
        db = sqlite3.connect(self.state / "fleets/t/fleet.sqlite3")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT count(*) FROM workers").fetchone(), (1,))
        with db:
            db.execute("UPDATE workers SET block='block:1'")
        self.assertIn("pi-resume", self.fleet(*start, REX_BLOCK="b").stderr)

    def test_replaced_start_never_receives_the_prompt(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.executescript(fleet.schema)
        for harness in ("pi", "claude"):
            with (
                self.subTest(harness=harness),
                patch.object(fleet, "db", db, create=True),
                patch.object(fleet, harness + "_record") as record,
            ):

                def create(*args):
                    db.execute(
                        "INSERT INTO workers VALUES('coordinator',?,NULL,NULL)",
                        (harness + "_old",),
                    )

                def replace_then_resume(*args, **kwargs):
                    with db:
                        db.execute("UPDATE workers SET sid=?", (harness + "_new",))
                    getattr(fleet, harness + "_resume")(*args, **kwargs)

                with self.assertRaisesRegex(SystemExit, "replaced"):
                    fleet.start_local(
                        "model", self.home, create, replace_then_resume, "private brief"
                    )
                record.assert_not_called()

    def test_launch_timeout_does_not_print_the_brief(self):
        with patch(
            "fleet.subprocess.check_output",
            side_effect=subprocess.TimeoutExpired(
                ["rex", "window", "new", "private brief"], 20
            ),
        ):
            with self.assertRaisesRegex(subprocess.TimeoutExpired, "timed out") as exc:
                fleet.cmd("rex", "window", "new", "private brief")
            self.assertNotIn("private brief", str(exc.exception))

    def test_prompt_limit_applies_before_stripping_whitespace(self):
        brief = self.home / "brief.md"
        brief.write_text("a" + " " * 8000)
        with self.assertRaises(SystemExit):
            fleet.first_prompt(brief)
        brief.write_text("é" * 8000)
        self.assertTrue(fleet.first_prompt(brief).endswith("é" * 8000))

    def test_first_prompt_reaches_the_manager_with_a_label(self):
        self.tool("pi", "echo 'provider model context'; echo 'openai gpt-x 1M'")
        self.tool("claude", "echo '[]'")
        self.tool("rex", f"printf '%s\\n' \"$@\" > {self.home}/args; exit 1")
        brief = self.home / "brief.md"
        for action, ref in [("pi-start", "openai/gpt-x"), ("claude-start", "opus")]:
            with self.subTest(action=action):
                start = ["--fleet", action, action, ref, "."]
                brief.write_text(" ")
                for path in (brief, self.home / "missing"):
                    result = self.fleet(*start, "--prompt-file", path, REX_BLOCK="b")
                    self.assertIn("prompt file", result.stderr)
                    self.assertFalse((self.state / "fleets" / action).exists())
                brief.write_text("--Start APP-1\n")
                self.fleet(*start, "--prompt-file", brief, REX_BLOCK="b")
                sent = (self.home / "args").read_text()
                self.assertTrue(sent.endswith("\n\n--Start APP-1\n"), sent)
                self.assertIn("a person or another agent", sent)
                self.assertIn("approve no merge", sent)
                self.fleet(*start, REX_BLOCK="b")
                self.assertNotIn("APP-1", (self.home / "args").read_text())

    def test_a_mistyped_worker_model_does_not_use_up_the_ticket(self):
        self.tool(
            "opencode", '[ "$1" = models ] && echo openai/gpt-x || echo \'{"data":{}}\''
        )
        env = {"OPENCODE_SESSION_ID": "ses_a", "REX_BLOCK": "b"}
        self.fleet("register", "coordinator", **env)
        result = self.fleet("spawn", "APP-1", "openai/typo", ".", **env)
        self.assertIn("opencode models", result.stderr)
        self.assertNotIn("app-1", self.fleet("status").stdout.lower())

    def test_doctor_needs_one_harness_and_changes_nothing(self):
        self.tool("rex", "echo 'rex 1.0.1'")
        result = self.fleet("doctor", REX_BLOCK="b")
        self.assertEqual(result.returncode, 1)
        self.assertIn("No harness is ready", result.stdout)
        self.tool("pi", "echo 'provider model'; echo 'openai gpt-x'")
        result = self.fleet("doctor", REX_BLOCK="b")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Claude Code isn't installed (optional)", result.stdout)
        self.assertEqual(self.fleet("doctor").returncode, 1)
        self.assertFalse((self.home / ".local").exists())

    def test_doctor_does_not_count_a_broken_harness(self):
        self.tool("rex", "echo 'rex 1.0.1'")
        self.tool("opencode", "exit 1")
        result = self.fleet("doctor", REX_BLOCK="b")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("warn  OpenCode doesn't run", result.stdout)
        self.assertIn("opencode --version", result.stdout)
        self.assertIn("No harness is ready", result.stdout)
        self.tool("pi", "echo 'provider model'; echo 'openai gpt-x'")
        result = self.fleet("doctor", REX_BLOCK="b")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("warn  OpenCode doesn't run", result.stdout)

    @unittest.skipUnless(
        shutil.which("node") and shutil.which("git"), "needs node, git"
    )
    def test_example_project(self):
        root = self.home / "copy"
        env = {k: v for k, v in os.environ.items() if not k.startswith("REX")}
        env["HOME"] = str(self.home)

        def run(*args, cwd=here, ok=True):
            result = subprocess.run(
                args, cwd=cwd, env=env, capture_output=True, text=True, check=False
            )
            if ok:
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return result

        setup = [sys.executable, "examples/reading-list/setup.py", str(root)]
        self.assertIn("--fleet example ", run(*setup).stdout)
        self.assertIn("--reset", run(*setup, ok=False).stderr)
        app = root / "app"
        self.assertEqual(
            run("node", "checks/check.js", cwd=app, ok=False).returncode, 1
        )
        for name, (feature, code) in solutions.items():
            (root / name / f"features/{feature}.js").write_text(code + "\n")
            run("node", "checks/check.js", name, cwd=root / name)
            run("git", "commit", "-qam", name, cwd=root / name)
        # Each order has to do something. Turn off only sorting by author.
        sort = root / "app-2/features/sort.js"
        sort.write_text(
            solutions["app-2"][1].replace("author: b => b.author", "author: null")
        )
        result = run("node", "checks/check.js", "APP-2", cwd=root / "app-2", ok=False)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("FAIL  APP-2", result.stdout)
        run("git", "restore", ".", cwd=root / "app-2")
        run("git", "switch", "-qc", "combined", cwd=app)
        run("git", "merge", "-q", "--no-edit", *solutions, cwd=app)
        self.assertEqual(
            run("node", "checks/check.js", cwd=app).stdout.count("pass"), 4
        )
        combined = app / "features/sort.js"
        combined.write_text(
            combined.read_text().replace("author: b => b.author", "author: null")
        )
        result = run("node", "checks/check.js", cwd=app, ok=False)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.count("FAIL"), 1, result.stdout)
        self.assertIn("FAIL  APP-2", result.stdout)
        run(*setup, "--reset")
        self.assertEqual(run("git", "branch", "--list", "combined", cwd=app).stdout, "")
        other = self.home / "mine"
        other.mkdir()
        self.assertNotEqual(
            run(*setup[:-1], str(other), "--reset", ok=False).returncode, 0
        )
        self.assertTrue(other.exists())


if __name__ == "__main__":
    unittest.main()
