#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Foreground reminders for a Pi or Claude Code coordinator about its tickets."""

import argparse
import os
import sqlite3
import subprocess
import time
from contextlib import closing, nullcontext
from pathlib import Path

import fleet
import pulls

PREFIX = "Automatic sweep (not approval or a restart request). Check mail, jobs and holds first.\n"


def identify():
    """Take the fleet and session from the environment. False if it's no coordinator's."""
    fleet.me = os.getenv("REX_FLEET_CLAUDE_SESSION") or os.getenv(
        "REX_FLEET_PI_SESSION"
    )
    fleet.fleet_name = os.getenv("REX_FLEET")
    if (
        not fleet.me
        or not (fleet.is_pi(fleet.me) or fleet.is_claude(fleet.me))
        or not fleet.fleet_name
    ):
        return False
    fleet.state = fleet.registry(
        fleet.fleet_name, Path.home() / ".local/share/rex-fleet"
    )
    return True


def ownership():
    if fleet.worker("coordinator")["sid"] != fleet.me:
        raise SystemExit("Not the current coordinator; start from its session")
    # Detect a shift and undo even if both happened between polls.
    started, undone, pending = fleet.db.execute(
        "SELECT count(started), count(undone), count(*) - count(started) FROM shifts"
    ).fetchone()
    if pending:
        raise SystemExit(
            "Shift pending; restart the sweep after the handoff or cancellation"
        )
    return started, undone


def watched(path):
    return set(path.read_text(encoding="utf-8").lower().split()) - {"coordinator"}


def tickets(path):
    """Every attached ticket, and whether it's on the watchlist."""
    names = watched(path)
    return {
        name: (sid, block, name in names)
        for name, sid, block in fleet.db.execute(
            "SELECT name,sid,block FROM workers WHERE manager=? AND block IS NOT NULL",
            (fleet.me,),
        )
        if fleet.is_pi(sid) or fleet.is_claude(sid)
    }


def mode(sid):
    try:
        if fleet.is_claude(sid):
            if not hasattr(fleet, "native_status"):
                raise ValueError("Install mixed harness support first")
            status = fleet.native_status(sid)
        else:
            status = fleet.pi_call(sid, "status")
    except (FileNotFoundError, ConnectionRefusedError):
        return "offline"
    if isinstance(status, dict) and isinstance(status.get("idle"), bool):
        return "idle" if status["idle"] else "busy"
    raise ValueError("Unexpected Pi status; check the Pi extension")


def latest(sid):
    return fleet.db.execute(
        """SELECT id,sender,CAST(strftime('%s',created) AS INTEGER),opened,later.mail
           FROM messages LEFT JOIN later ON later.mail=id
           WHERE (sender=? AND recipient=?) OR (sender=? AND recipient=?)
           ORDER BY id DESC LIMIT 1""",
        (sid, fleet.me, fleet.me, sid),
    ).fetchone()


def landed(path):
    """Attached tickets with no recorded PR open: their PRs, merged PRs and last merge."""
    if not fleet.db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='pr_released'"
    ).fetchone():
        return {}  # No Fleet command has run since the update that added it.
    found = {}
    for name in tickets(path):
        refs = [tuple(ref) for ref in pulls.recorded(fleet, name)]
        try:
            result = pulls.merged(refs)
        except subprocess.TimeoutExpired:
            print("GitHub isn't answering; skipping merges this pass", flush=True)
            break  # Don't hold up the other reminders once per ticket.
        except (OSError, TypeError, ValueError, subprocess.SubprocessError):
            print(f"{name}: can't read its PRs on GitHub; skipping", flush=True)
            continue
        if result:
            found[name] = refs, *result
    return found


def poll(path, epoch, previous, send):
    if ownership() != epoch:
        raise SystemExit(
            "Shift changed; restart the sweep from the current coordinator"
        )
    finished = landed(path)  # Network calls, so before the status checks and lock.
    observed = {}
    current = {}
    for name, (sid, block, _) in tickets(path).items():
        last = latest(sid)
        try:
            observed[sid, block] = (last[0] if last else None, mode(sid))
        except (TimeoutError, ValueError) as exc:
            print(f"{name}: skipping uncertain status ({exc})", flush=True)
            # Not answering doesn't show that a busy stretch ended.
            stretch = (sid, block, "busy")
            if stretch in previous:
                current[stretch] = previous[stretch]
    alerts = []
    # Never resolve 'coordinator' through a separate CLI send: a retired session
    # can mail its successor. Recheck and store self-mail under the shift lock.
    with fleet.ownership_lock() if send else nullcontext():
        if ownership() != epoch:
            raise SystemExit(
                "Shift changed; restart the sweep from the current coordinator"
            )
        now = time.time()
        tick = time.monotonic()
        for name, (sid, block, listed) in sorted(tickets(path).items()):
            if (sid, block) not in observed:
                continue
            sampled_number, state = observed[sid, block]
            if state == "busy":
                # New mail doesn't restart this clock: a hung worker still gets some.
                stretch = (sid, block, "busy")
                current[stretch] = previous.get(stretch, (tick, int(now)))
                began, since = current[stretch]
                if tick - began >= 3600:
                    why = "busy for at least 60 minutes; look for a hung command"
                    alerts.append((f"{name}: ", why, since))
            refs, merged, when = finished.get(name, (None, None, now))
            if (
                state != "busy"
                and now - when >= 1800
                and refs == [tuple(ref) for ref in pulls.recorded(fleet, name)]
            ):
                # Merged PRs are in the tag, so a later merge gets its own reminder.
                done = " ".join(f"{repo}#{number}" for repo, number in merged)
                why = "still open; finish pre-close and close it, or say why not"
                alerts.append((f"{name} (merged {done}): ", why, 0))
            if not listed:
                continue
            last = latest(sid)
            if not last or last[0] != sampled_number:
                continue
            number, sender, created, opened, deferred = last
            # A shift can transfer an unread report without transferring the
            # later reply sent by the previous coordinator.
            answered = (
                sender == sid
                and fleet.db.execute(
                    """SELECT 1 FROM messages WHERE recipient=? AND id>? AND sender IN (
                       SELECT predecessor FROM shifts WHERE started IS NOT NULL
                       UNION SELECT successor FROM shifts WHERE started IS NOT NULL
                   ) LIMIT 1""",
                    (sid, number),
                ).fetchone()
            )
            if deferred and not opened:
                continue  # Don't wake the coordinator early for held mail.
            key = (sid, block, number, state)
            current[key] = previous.get(key, tick)
            elapsed = tick - current[key]
            reason = None
            if (
                sender == sid
                and not answered
                and not deferred
                and now - created >= 600
                and (not opened or state != "busy")
            ):
                reason = "report without later reply"
            elif state == "offline" and elapsed >= 300:
                reason = "offline for at least 5 minutes"
            elif state == "idle" and elapsed >= 1800:
                reason = "idle for at least 30 minutes"
            if reason:
                alerts.append((f"{name} #{number}: ", reason, 0))

        # Self-mail is the durable receipt, even across restarts and concurrent
        # sweeps. A status change alone never re-arms a reminder for this mail.
        if alerts:
            for body, created in fleet.db.execute(
                # A shift moves unread receipts but preserves their sender.
                """WITH managers(sid) AS (
                       SELECT ? UNION SELECT predecessor FROM shifts WHERE started IS NOT NULL
                       UNION SELECT successor FROM shifts WHERE started IS NOT NULL
                   )
                   SELECT body,CAST(strftime('%s',created) AS INTEGER) FROM messages
                   WHERE sender IN managers AND recipient IN managers
                   AND substr(body,1,?)=? ORDER BY id DESC""",
                (fleet.me, len(PREFIX), PREFIX),
            ):
                if now - created < 900:
                    alerts = []
                    break
                # A busy reminder counts only for the stretch it was sent in.
                alerts = [
                    (tag, why, since)
                    for tag, why, since in alerts
                    if "\n" + tag not in body or created < since
                ]
                if not alerts:
                    break
        if alerts:
            body = PREFIX
            for tag, reason, _ in alerts:
                line = tag + reason + "\n"
                if len(body) + len(line) > 8000:
                    break  # remaining tickets are eligible next time
                body += line
            if send:
                number = fleet.db.execute(
                    "INSERT INTO messages(sender,recipient,body) VALUES(?,?,?)",
                    (fleet.me, fleet.me, body),
                ).lastrowid
            else:
                print(body, end="", flush=True)
    if not send and not alerts:
        print(f"Checked {len(observed)} tickets; no reminder due", flush=True)
    if alerts and send:
        print("Stored", number, flush=True)
        with fleet.ownership_lock():
            # A pending (not accepted) shift still leaves this inbox ours.
            # Finish delivery of committed mail before stopping the sweep.
            if fleet.worker("coordinator")["sid"] == fleet.me:
                try:
                    fleet.notify(number)
                except (FileNotFoundError, ConnectionRefusedError):
                    print("Coordinator offline; it can still read this", flush=True)
            ownership()
    return current


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("watchlist", type=Path, help="file listing active ticket names")
    parser.add_argument(
        "--send", action="store_true", help="mail this coordinator instead of printing"
    )
    parser.add_argument(
        "--minutes",
        type=int,
        default=0,
        help="poll every five minutes for up to 2160 minutes (default: once)",
    )
    args = parser.parse_args()
    if not 0 <= args.minutes <= 2160:
        parser.error("use 0 to 2160 minutes")
    if not identify():
        parser.error("run from a fleet's Pi or Claude Code coordinator session")
    uri = (fleet.state / "fleet.sqlite3").as_uri() + (
        "?mode=rw" if args.send else "?mode=ro"
    )
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as fleet.db:
        fleet.db.row_factory = sqlite3.Row
        epoch = ownership()
        previous = {}
        end = time.monotonic() + args.minutes * 60
        while True:
            previous = poll(args.watchlist, epoch, previous, args.send)
            if time.monotonic() + 300 >= end:
                break
            time.sleep(300)
            if time.monotonic() >= end:
                break


if __name__ == "__main__":
    try:
        main()
    except (OSError, sqlite3.Error, ValueError) as exc:
        raise SystemExit(
            f"Sweep stopped: {exc}. Check fleet status and read mail before retrying."
        ) from exc
