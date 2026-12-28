#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Dispatch queued work from a Pi coordinator to Pi and native Claude tickets."""

import argparse
import json
import os
import sqlite3
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

import fleet

SCHEMA = """
CREATE TABLE IF NOT EXISTS dispatch_limits(provider TEXT PRIMARY KEY, ceiling INTEGER, epoch TEXT);
CREATE TABLE IF NOT EXISTS dispatch_queue(
 id INTEGER PRIMARY KEY, name TEXT, sid TEXT, block TEXT, model TEXT, epoch TEXT,
 brief TEXT, dependencies TEXT, priority INTEGER, earliest INTEGER,
 state TEXT, reason TEXT, mail INTEGER UNIQUE);
CREATE UNIQUE INDEX IF NOT EXISTS dispatch_ticket ON dispatch_queue(name)
 WHERE state NOT IN ('done','cancelled');
"""


def epoch(*, recording_observation=False):
    if not fleet.is_pi(fleet.me) or fleet.myself() != "coordinator":
        raise SystemExit("Current Pi coordinator required")
    started, undone, pending = fleet.db.execute(
        "SELECT count(started),count(undone),count(*)-count(started) FROM shifts"
    ).fetchone()
    if pending and not recording_observation:
        raise SystemExit("Shift pending; dispatch stopped")
    return json.dumps([fleet.me, started, undone])


def roster():
    return [
        tuple(r)
        for r in fleet.db.execute(
            "SELECT name,sid,block,manager FROM workers WHERE block IS NOT NULL OR name='coordinator' ORDER BY name"
        )
    ]


def sample(rows, monitor_epoch=None):
    result = {}
    for name, sid, block, manager in rows:
        if (
            not block
            or not (fleet.is_pi(sid) or fleet.is_claude(sid))
            or (name != "coordinator" and manager != fleet.me)
        ):
            raise ValueError(f"Cannot account for {name}; verify its attachment")
        # Bind this probe to the reservation present when it starts, not
        # the roster at tick start or a replacement approved mid-probe.
        # The revision check defers any new job to a fresh dispatch sample.
        job = None
        if monitor_epoch is not None:
            job = fleet.db.execute(
                """SELECT id,model FROM dispatch_queue WHERE sid=? AND epoch=?
                   AND state IN ('ready','running','blocked')""",
                (sid, monitor_epoch),
            ).fetchone()
        status = fleet.scheduled_status(sid)
        if fleet.is_claude(sid) and status.get("model") is None:
            # Neither live nor configured model available. Count capacity only.
            status = {**status, "model": "claude-code/"}
        if (
            not isinstance(status, dict)
            or type(status.get("idle")) is not bool
            or not isinstance(status.get("model"), str)
            or (
                not all(status["model"].partition("/")[::2])
                and not fleet.is_claude(sid)
            )
        ):
            raise ValueError(f"Unknown status or provider: {name}")
        if job and job["model"] != status["model"]:
            # A pending shift can be cancelled. Persist the mismatch first.
            with fleet.ownership_lock():
                if epoch(recording_observation=True) != monitor_epoch:
                    raise SystemExit("Coordinator changed")
                fleet.invalidate_dispatch(job["id"])
            if epoch() != monitor_epoch:
                raise SystemExit("Coordinator changed")
        result[name] = (sid, block, status["model"], status["idle"])
    return result


def provider(model):
    return model.split("/", 1)[0]


def tasks():
    return {
        r["id"]: r
        for r in fleet.db.execute(
            "SELECT * FROM dispatch_queue ORDER BY priority DESC,id"
        )
    }


def enqueue(name, brief, deps, priority, earliest):
    if name == "coordinator" or not brief.strip() or len(brief) > 8000:
        raise ValueError("Use an attached ticket and a brief of 1–8000 characters")
    before = epoch()
    rows = roster()
    target = [r for r in rows if r[0] == name]
    if not target:
        raise ValueError("No attached ticket")
    sid, block, model, _ = sample(target)[name]
    if not model.partition("/")[2]:
        raise ValueError("Cannot verify the current model; do not automate this ticket")
    with fleet.ownership_lock():
        if before != epoch() or rows != roster():
            raise SystemExit("Fleet changed; check the ticket again")
        existing = tasks()
        if any(d not in existing or existing[d]["state"] == "cancelled" for d in deps):
            raise ValueError("Dependencies must be existing, non-cancelled job IDs")
        number = fleet.db.execute(
            """INSERT INTO dispatch_queue(name,sid,block,model,epoch,brief,dependencies,priority,earliest,state)
            VALUES(?,?,?,?,?,?,?,?,?,'ready')""",
            (
                name,
                sid,
                block,
                model,
                before,
                brief,
                json.dumps(deps),
                priority,
                earliest,
            ),
        ).lastrowid
    print("Queued", number, name, model)


def change(number, action, reason):
    withdraw = False
    with fleet.ownership_lock():
        current = epoch()
        job = tasks().get(number)
        allowed = {
            "block": ("running", "ready"),
            "done": ("running", "blocked"),
            "cancel": ("ready", "blocked", "running", "reconcile"),
            "resume": ("blocked",),
        }
        if not job or job["state"] not in allowed[action] or not reason.strip():
            raise ValueError("Invalid transition or missing evidence/reason")
        if action == "resume" and current != job["epoch"]:
            raise ValueError("Stale approval: reconcile, cancel and enqueue again")
        if action == "done" and not job["mail"]:
            raise ValueError("Undispatched task cannot satisfy a dependency")
        if (
            job["mail"]
            and fleet.db.execute(
                "SELECT 1 FROM messages WHERE id=? AND opened IS NULL", (job["mail"],)
            ).fetchone()
        ):
            if action != "cancel":
                raise ValueError(
                    "Outstanding assignment; reconcile before releasing the slot"
                )
            withdraw = True
            # A handoff or out-of-band model change can make the brief
            # permanently unreadable. Retire the notice without claiming a read.
            fleet.db.execute(
                "UPDATE messages SET opened='withdrawn' WHERE id=?", (job["mail"],)
            )
        state = {
            "resume": "ready",
            "done": "done",
            "block": "blocked",
            "cancel": "cancelled",
        }[action]
        fleet.db.execute(
            "UPDATE dispatch_queue SET state=?,reason=? WHERE id=?",
            (state, reason, number),
        )
    if withdraw:
        # Commit cancellation first. Even if the bridge is offline or a
        # notification already began a turn, the brief cannot be read.
        try:
            if fleet.is_claude(job["sid"]):
                from claude_bridge import forget

                forget(fleet.state, job["sid"], job["mail"])
            else:
                fleet.pi_call(job["sid"], "withdraw", mail=job["mail"])
        except (OSError, ValueError) as exc:
            raise SystemExit(
                f"Cancelled job {number}; verify pending notice {job['mail']}: {exc}"
            ) from exc


def select_job(current, observed):
    jobs = tasks()
    limits = dict(
        fleet.db.execute(
            "SELECT provider,ceiling FROM dispatch_limits WHERE epoch=?", (current,)
        )
    )
    for job in jobs.values():
        if job["state"] == "reconcile" and job["mail"] is not None:
            raise ValueError(f"Reconcile job {job['id']} before dispatch")
    running = {j["name"]: j for j in jobs.values() if j["state"] == "running"}
    for name, j in running.items():
        if (
            observed.get(name, ())[:3] != (j["sid"], j["block"], j["model"])
            or j["epoch"] != current
        ):
            raise ValueError(f"Reconcile running job {j['id']} before dispatch")
    used = Counter()
    occupied = set()
    for name, (sid, _, model, is_idle) in observed.items():
        unread = fleet.db.execute(
            "SELECT 1 FROM messages WHERE recipient=? AND opened IS NULL LIMIT 1",
            (sid,),
        ).fetchone()
        if name == "coordinator" or name in running or not is_idle or unread:
            used[provider(model)] += 1
            occupied.add(name)
    for j in jobs.values():
        name = j["name"]
        p = provider(j["model"])
        if (
            j["state"] != "ready"
            or j["epoch"] != current
            or j["earliest"] > time.time()
            or name in occupied
        ):
            continue
        if observed.get(name, ())[:3] != (j["sid"], j["block"], j["model"]) or used[
            p
        ] >= limits.get(p, 0):
            continue
        if all(jobs[d]["state"] == "done" for d in json.loads(j["dependencies"])):
            return j
    return None


def step(expected, send):
    if epoch() != expected:
        raise SystemExit("Coordinator changed")
    rows = roster()
    revision = fleet.db.execute("PRAGMA data_version").fetchone()[0]
    observed = sample(rows, expected if send else None)
    with fleet.ownership_lock():
        if (
            epoch() != expected
            or rows != roster()
            or revision != fleet.db.execute("PRAGMA data_version").fetchone()[0]
        ):
            print("State changed during sample; retry next tick")
            return
        job = select_job(expected, observed)
        if not job:
            return
        if not send:
            print("Would dispatch", job["id"], job["name"], job["model"])
            return
        # One durable assignment and reservation. A lost notification must not
        # enqueue another copy, even if two scheduler processes are active.
        number = fleet.db.execute(
            "INSERT INTO messages(sender,recipient,body) VALUES(?,?,?)",
            (fleet.me, job["sid"], job["brief"]),
        ).lastrowid
        fleet.db.execute("INSERT INTO assignments VALUES(?,'')", (number,))
        if fleet.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='preclosed'"
        ).fetchone():
            fleet.db.execute(
                "DELETE FROM preclosed WHERE sid IN (?,?)", (fleet.me, job["sid"])
            )
        fleet.db.execute(
            "UPDATE dispatch_queue SET state='running',mail=? WHERE id=?",
            (number, job["id"]),
        )
    print("Reserved", job["id"], job["name"], job["model"], "mail", number, flush=True)
    with fleet.ownership_lock():
        if epoch() != expected:
            raise SystemExit("Handoff after reservation; reconcile stored mail")
        fleet.notify(number)


def command(args):
    initial = epoch()
    fleet.db.executescript(SCHEMA)
    if args.action == "limit":
        with fleet.ownership_lock():
            if initial != epoch() or args.count < 0:
                raise ValueError(
                    "Use a nonnegative ceiling under the current coordinator"
                )
            fleet.db.execute(
                "INSERT OR REPLACE INTO dispatch_limits VALUES(?,?,?)",
                (args.provider, args.count, initial),
            )
    elif args.action == "add":
        enqueue(
            args.ticket,
            args.file.read_text(encoding="utf-8"),
            args.after,
            args.priority,
            args.earliest,
        )
    elif args.action == "status":
        print(
            "Limits",
            dict(
                fleet.db.execute(
                    "SELECT provider,ceiling FROM dispatch_limits WHERE epoch=?",
                    (initial,),
                )
            ),
        )
        for job in tasks().values():
            print(
                json.dumps(
                    {
                        k: job[k]
                        for k in (
                            "id",
                            "name",
                            "model",
                            "state",
                            "priority",
                            "dependencies",
                            "earliest",
                            "mail",
                            "reason",
                        )
                    }
                    | {"stale": job["epoch"] != initial}
                )
            )
    elif args.action == "run":
        if not 0 <= args.minutes <= 2160:
            raise ValueError("Use 0–2160 minutes")
        end = time.monotonic() + args.minutes * 60
        while True:
            step(initial, args.send)
            if time.monotonic() + 60 >= end:
                break
            time.sleep(60)
            if time.monotonic() >= end:
                break
    else:
        change(args.id, args.action, args.reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    limits = commands.add_parser("limit")
    limits.add_argument("provider")
    limits.add_argument("count", type=int)
    add = commands.add_parser("add", help="authorize a brief for automatic assignment")
    add.add_argument("ticket")
    add.add_argument("file", type=Path)
    add.add_argument("--after", type=int, action="append", default=[])
    add.add_argument("--priority", type=int, default=0)
    add.add_argument("--earliest", type=int, default=0, help="Unix timestamp")
    commands.add_parser("status")
    run = commands.add_parser("run")
    run.add_argument("--minutes", type=int, default=0)
    run.add_argument("--send", action="store_true")
    for name in ("block", "done", "cancel", "resume"):
        sub = commands.add_parser(name)
        sub.add_argument("id", type=int)
        sub.add_argument("reason")
    args = parser.parse_args()
    fleet.me = os.getenv("REX_FLEET_PI_SESSION")
    fleet.fleet_name = os.getenv("REX_FLEET")
    if not fleet.me or not fleet.fleet_name:
        parser.error("Run in the current Pi coordinator")
    fleet.state = fleet.registry(
        fleet.fleet_name, Path.home() / ".local/share/rex-fleet"
    )
    uri = (fleet.state / "fleet.sqlite3").as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as fleet.db:
        fleet.db.row_factory = sqlite3.Row
        command(args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise SystemExit(
            f"Scheduler stopped: {exc}. Check queue and mail before retrying."
        ) from exc
