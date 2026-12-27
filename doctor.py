# SPDX-License-Identifier: Apache-2.0
"""Check this machine's setup. Reads only: starts no server, session or model call."""

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

# The versions Fleet was last tried with. Others may work.
tested = {"rex": "1.0.1", "pi": "1.12.0", "claude": "2.1.358", "opencode": "2.6.7"}


def run(*args):
    """Return a command's output, or None if it fails."""
    try:
        return subprocess.run(
            args, capture_output=True, text=True, timeout=20, check=True
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None


def say(mark, text, fix=None):
    print(f"  {mark:<5} {text}")
    if fix:
        print(f"        {fix}")


def check_python():
    found = sys.version.split()[0]
    if sys.version_info < (3, 10):
        say("FIX", f"Python {found} is too old", "Install Python 3.10 or later.")
        return False
    say("ok", f"Python {found}, SQLite {sqlite3.sqlite_version}")
    return True


def check_rex():
    if not shutil.which("rex"):
        say(
            "FIX",
            "Rex isn't on PATH",
            "Install it from https://www.superlogical.com/rex/docs/installation, "
            "then run this in a Rex tab.",
        )
        return False
    version = (run("rex", "--autostart=false", "version") or "unknown").splitlines()[0]
    say("ok", f"{version} (tried with {tested['rex']})")
    block = os.getenv("REX_BLOCK")
    if not block:
        say(
            "FIX",
            "This shell isn't in a Rex tab",
            "Open a tab in Rex and run it there.",
        )
        return False
    if run("rex", "--autostart=false", "block", "inspect", block, "--json") is None:
        say(
            "FIX",
            "Rex can't find this tab (REX_BLOCK is out of date)",
            "Open a new Rex tab and run it there.",
        )
        return False
    say("ok", "Running in a Rex tab")
    return True


def check_pi():
    models = (run("pi", "--list-models") or "").splitlines()[1:]
    if not models:
        return "lists no models", "Open pi and use /login, or set a provider's API key."
    return None


def check_claude():
    try:
        if not json.loads(run("claude", "auth", "status") or "{}").get("loggedIn"):
            return "isn't signed in", "Run claude and sign in."
    except ValueError:
        pass  # An older version prints text. Its sessions will ask if needed.
    if run("claude", "agents", "--json") is None:
        return "lacks 'claude agents --json'", "Run claude update."
    settings = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        if json.loads((settings / "settings.json").read_text()).get("disableAllHooks"):
            return (
                "has hooks turned off, so mail can't wake it",
                f"Remove disableAllHooks from {settings / 'settings.json'}.",
            )
    except (OSError, ValueError, AttributeError):
        pass
    return None


def check_harnesses():
    ready = []
    for tool, name, check, start in [
        ("pi", "Pi", check_pi, "pi-start; models: pi --list-models"),
        ("claude", "Claude Code", check_claude, "claude-start; models: opus, sonnet"),
        ("opencode", "OpenCode", None, "register; models: opencode models"),
    ]:
        if not shutil.which(tool):
            say("-", f"{name} isn't installed (optional)")
            continue
        version = run(tool, "--version")
        if version is None:
            say(
                "warn",
                f"{name} doesn't run",
                f"Try {tool} --version, then repair or reinstall it.",
            )
            continue
        version = (version or "unknown version").splitlines()[0]
        problem = check() if check else None
        if problem:
            say("warn", f"{name} {problem[0]}", problem[1])
            continue
        say(
            "ok",
            f"{name}: {version} (tried with {tested[tool]})",
            f"Start with {start}",
        )
        ready.append(name)
    if not ready:
        say(
            "FIX",
            "No harness is ready",
            "Set up Pi, Claude Code or OpenCode. One is enough.",
        )
    return bool(ready)


def check_extras():
    for tool, use in [
        ("git", "worktrees, and the example project"),
        ("node", "the example project's checks"),
    ]:
        if shutil.which(tool):
            say("ok", f"{tool} (for {use})")
        else:
            say("-", f"{tool} isn't installed (only needed for {use})")


def show_fleets(names):
    root = Path.home() / ".local/share/rex-fleet"
    if not names:
        say("-", "None yet")
    for name in names:
        path = (root if name == "default" else root / "fleets" / name) / "fleet.sqlite3"
        try:
            db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=2)
            try:
                rows = db.execute("SELECT name,block FROM workers").fetchall()
            finally:
                db.close()
        except sqlite3.Error as exc:
            say("warn", f"{name}: can't read {path} ({exc})")
            continue
        tickets = [row for row in rows if row[0] != "coordinator"]
        if len(rows) == len(tickets):
            say("warn", f"{name}: no manager", "Run its start command again.")
        else:
            tabs = sum(1 for row in tickets if row[1])
            say("ok", f"{name}: {len(tickets)} tickets, {tabs} with a recorded tab")


def main(names):
    print("Needed")
    results = [check_python(), check_rex()]
    print("Harnesses (one is enough)")
    results.append(check_harnesses())
    print("Extras")
    check_extras()
    print("Fleets on this machine")
    show_fleets(names)
    print()
    if all(results):
        print("Ready to start a fleet.")
        return 0
    print("Not ready yet. Fix the lines marked FIX.")
    return 1
