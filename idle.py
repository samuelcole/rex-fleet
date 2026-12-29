#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded check for unused fleet capacity, independent of the ticket watchlist."""

import argparse
import json
import os
import sqlite3
import time
from collections import Counter
from contextlib import closing, nullcontext
from pathlib import Path

import fleet
import sweep

PREFIX = "Fleet capacity check (not approval). "
INTERVAL = 300


def plan(path, now):
    # No shell commands, paths to execute, or free-form text in notifications.
    with path.open("rb") as stream:
        raw = stream.read(16385)
        if len(raw) > 16384:
            raise ValueError("Plan too large")
        data = json.loads(raw)
        updated = os.fstat(stream.fileno()).st_mtime
    if not isinstance(data, dict) or set(data) - {"jobs", "blocked_until", "reason"}:
        raise ValueError("Expected jobs and optional blocked_until and reason")
    jobs = data.get("jobs")
    if (
        not isinstance(jobs, list)
        or len(jobs) > 256
        or any(type(p) is not int or not 1 < p <= 2147483647 for p in jobs)
    ):
        raise ValueError("jobs must list local PIDs")
    until = data.get("blocked_until", 0)
    if type(until) is not int or not 0 <= until <= updated + 3600 or until > now + 3600:
        raise ValueError("Use a Unix timestamp at most one hour after writing the plan")
    if until and (
        not isinstance(data.get("reason"), str) or not data["reason"].strip()
    ):
        raise ValueError("Record why work is blocked")
    running = False
    for pid in jobs:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            continue
        running = True
    if until > now:
        return "blocked"
    return "jobs" if running else "idle"


def snapshot():
    return tuple(
        fleet.db.execute(
            "SELECT name,sid,block FROM workers WHERE block IS NOT NULL OR name='coordinator' ORDER BY name"
        ).fetchall()
    )


def activity(rows, path):
    uncertain = False
    for name, sid, block in rows:
        if not block or not (fleet.is_pi(sid) or fleet.is_claude(sid)):
            uncertain = True
            continue
        try:
            state = sweep.mode(sid)
        except (OSError, ValueError):
            state = "unknown"
        if state == "busy":
            return "busy"
        if state != "idle":
            uncertain = True
    try:
        state = plan(path, time.time())
    except (OSError, ValueError):
        return "unknown"
    if state == "blocked":
        return state
    return "unknown" if uncertain else state


def remind(epoch, rows, path, state, send):
    # Serialize with handovers and other monitors. Do not hold a lock during
    # harness probes. A new worker or changed plan invalidates this sample.
    with fleet.ownership_lock() if send else nullcontext():
        if sweep.ownership() != epoch:
            raise SystemExit("Manager changed; restart the capacity check")
        if rows != snapshot():
            return
        if state == "idle":
            try:
                if plan(path, time.time()) != "idle":
                    return
            except (OSError, ValueError):
                return
        if fleet.db.execute(
            """SELECT 1 FROM messages WHERE sender=? AND recipient=?
            AND substr(body,1,?)=? AND (opened IS NULL OR created >= datetime('now','-1 hour'))""",
            (fleet.me, fleet.me, len(PREFIX), PREFIX),
        ).fetchone():
            return
        text = PREFIX + (
            "Idle samples for at least 15 minutes; no listed job running. "
            if state == "idle"
            else "Cannot confirm session or job status. Check the monitor plan and fleet. "
        )
        text += (
            "Read mail and verify jobs, approvals and holds. Look for independent approved work. "
            "If all work is blocked, record why and set a bounded next check. Never override a hold."
        )
        if not send:
            print(text, flush=True)
            return
        number = fleet.db.execute(
            "INSERT INTO messages(sender,recipient,body) VALUES(?,?,?)",
            (fleet.me, fleet.me, text),
        ).lastrowid
    with fleet.ownership_lock():
        if fleet.worker("coordinator")["sid"] == fleet.me:
            fleet.notify(number)
        sweep.ownership()


class Monitor:
    def __init__(self):
        self.epoch = sweep.ownership()
        self.last = self.since = self.previous = None
        self.seconds = Counter()

    def poll(self, path, send=False):
        if sweep.ownership() != self.epoch:
            raise SystemExit("Manager changed; restart the capacity check")
        rows = snapshot()
        state = activity(rows, path)
        tick = time.monotonic()
        gap = 0 if self.last is None else tick - self.last
        same = self.previous == (rows, state) and gap <= INTERVAL * 2
        self.seconds[state if same else "unsampled"] += int(gap)
        if not same:
            self.since = tick
        self.previous, self.last = (rows, state), tick
        print(
            json.dumps(
                {"at": int(time.time()), "state": state, "seconds": self.seconds}
            ),
            flush=True,
        )
        if state in ("idle", "unknown") and tick - self.since >= 900:
            remind(self.epoch, rows, path, state, send)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument(
        "--minutes",
        type=int,
        required=True,
        help="1 to 2160; sample every five minutes",
    )
    parser.add_argument(
        "--send",
        action="store_true",
        help="send coordinator mail; otherwise print only",
    )
    args = parser.parse_args()
    if not 1 <= args.minutes <= 2160:
        parser.error("use 1 to 2160 minutes")
    fleet.me = os.getenv("REX_FLEET_PI_SESSION")
    fleet.fleet_name = os.getenv("REX_FLEET")
    if not fleet.me or not fleet.is_pi(fleet.me) or not fleet.fleet_name:
        parser.error("run from the current Pi coordinator")
    fleet.state = fleet.registry(
        fleet.fleet_name, Path.home() / ".local/share/rex-fleet"
    )
    uri = (fleet.state / "fleet.sqlite3").as_uri() + (
        "?mode=rw" if args.send else "?mode=ro"
    )
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as fleet.db:
        fleet.db.row_factory = sqlite3.Row
        monitor = Monitor()
        end = time.monotonic() + args.minutes * 60
        while time.monotonic() < end:
            monitor.poll(args.plan, args.send)
            if time.monotonic() + INTERVAL >= end:
                return
            time.sleep(INTERVAL)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise SystemExit(
            f"Capacity monitor stopped: {exc}. Check status and mail before restarting."
        ) from exc
