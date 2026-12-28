#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run one check from a Pi ticket and mail its exit status back to that ticket."""

import os
import sqlite3
import subprocess
import sys
from contextlib import closing, suppress
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import fleet


def attached(database, sid):
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        return db.execute(
            "SELECT name, block FROM workers WHERE sid=? AND name!='coordinator' "
            "AND block IS NOT NULL",
            (sid,),
        ).fetchone()


def log(message):
    # A broken log pipe must not change the check's exit status.
    with suppress(OSError):
        os.write(2, (message + "\n").encode(errors="replace"))


def main(command):
    if not command:
        sys.exit("Usage: python3 check.py COMMAND [ARG ...]")
    name = os.environ.get("REX_FLEET")
    sid = os.environ.get("REX_FLEET_PI_SESSION")
    if (
        not name
        or not sid
        or not fleet.is_pi(sid)
        or os.getenv("REX_FLEET_CLAUDE_SESSION")
    ):
        sys.exit("Run this inside an attached Pi ticket.")
    database = (
        fleet.registry(name, Path.home() / ".local/share/rex-fleet") / "fleet.sqlite3"
    )
    try:
        origin = attached(database, sid)
    except sqlite3.Error as exc:
        sys.exit(f"Check the fleet registration: {exc}")
    if not origin:
        sys.exit("Run this inside an attached worker, not the coordinator.")

    try:
        with subprocess.Popen(command) as child:
            try:
                code = child.wait()
            except KeyboardInterrupt:
                # Foreground Ctrl+C also reached the child. Report its actual exit.
                code = child.wait()
    except OSError as exc:
        log(f"Could not start check: {exc}")
        code = 127 if isinstance(exc, FileNotFoundError) else 126
    if code < 0:
        code = 128 - code
    log(f"Check exit: {code}")

    try:
        if attached(database, sid) != origin:
            log(
                "Ticket detached or changed; no wake sent. Review the local result on resume."
            )
            return code
        body = f"Background check exit: {code}. Notification only; no approval. Do not reply or rerun automatically."
        subprocess.run(
            [sys.executable, str(fleet.here), "--fleet", name, "send", origin[0], body],
            check=True,
            timeout=45,
        )
    except (OSError, sqlite3.Error, subprocess.SubprocessError):
        log("Wake unconfirmed; check unread mail before retrying.")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
