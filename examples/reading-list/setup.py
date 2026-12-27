#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Make a throwaway copy of the example, with a Git worktree for each ticket."""

import argparse
import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
fleet = here.parents[1] / "fleet.py"
marker = ".rex-fleet-example"
tickets = ["app-1", "app-2", "app-3"]


def git(directory, *args):
    subprocess.run(["git", "-C", str(directory), *args], check=True)


def claude_settings():
    """Let Claude Code run what the example needs, in these folders only."""
    cli = f"python3 {shlex.quote(str(fleet))}"
    commands = [cli, "node checks/check.js"]
    commands += [f"git {name}" for name in ("status", "diff", "log", "add", "commit")]
    return {"permissions": {"allow": [f"Bash({command}:*)" for command in commands]}}


def create(root):
    app = root / "app"
    (root / marker).write_text("Made by examples/reading-list/setup.py\n")
    shutil.copytree(here / "app", app)
    (app / ".claude").mkdir()
    (app / ".claude/settings.json").write_text(
        json.dumps(claude_settings(), indent=2) + "\n"
    )
    git(app, "init", "-q", "-b", "main")
    # Only this throwaway repository: don't depend on, or use, your Git identity.
    git(app, "config", "user.name", "Rex Fleet example")
    git(app, "config", "user.email", "example@localhost")
    git(app, "config", "commit.gpgsign", "false")
    git(app, "add", ".")
    git(app, "commit", "-q", "-m", "Start the reading list")
    for name in tickets:
        git(app, "worktree", "add", "-q", "-b", name, str(root / name))


def fleet_name():
    """Old example fleets keep their tickets, so use a new name each time."""
    used = subprocess.run(
        [sys.executable, str(fleet), "fleets"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    name, number = "example", 1
    while name in used:
        number += 1
        name = f"example-{number}"
    return name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory",
        nargs="?",
        default=str(Path.home() / "rex-fleet-example"),
        help="where to put it (default: ~/rex-fleet-example)",
    )
    parser.add_argument(
        "--reset", action="store_true", help="delete an earlier copy and start again"
    )
    args = parser.parse_args()
    root = Path(args.directory).expanduser().resolve()
    for tool in ("git", "node"):
        if not shutil.which(tool):
            raise SystemExit(f"The example needs {tool} on PATH")
    if root.exists():
        if not (root / marker).is_file():
            raise SystemExit(f"{root} exists and isn't a copy of this example")
        if not args.reset:
            raise SystemExit(f"{root} exists. To start again, add --reset")
        shutil.rmtree(root)
    root.mkdir(parents=True)
    create(root)
    start = f"python3 {shlex.quote(str(fleet))} --fleet {fleet_name()}"
    app = shlex.quote(str(root / "app"))
    print(f"""Ready: {root}

1. In a Rex tab, start a coordinator with one of these:

   {start} pi-start PROVIDER/MODEL {app}
   {start} claude-start sonnet {app}

   For OpenCode, run opencode in {app}
   and ask it to run: {start} register coordinator

2. Open the coordinator's tab. Give it this prompt, with a model for the workers:

{(here / "PROMPT.md").read_text().strip()}
""")


if __name__ == "__main__":
    main()
