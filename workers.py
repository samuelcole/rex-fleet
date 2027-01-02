# SPDX-License-Identifier: Apache-2.0
"""The workers line: who is thinking, computing, blocked or idle. Read-only."""

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

GROUPS = ("Thinking", "Computing", "Blocked", "Idle", "Unknown")
STEPS = ("message", "custom_message", "user", "assistant")
PROMPT = "You: a prompt in its tab"
SCRIPT = r"[^-=:][^=:]*(/[^=:/]+|\.(sh|py|rb|pl|[cm]?[jt]s))|/[^=:/]+"
RUNNERS = r"(ba|da|z)?sh|[Pp]ython[\d.]*|node|perl|ruby|env|nohup"
errors = (OSError, KeyError, TypeError, ValueError, AttributeError, subprocess.SubprocessError)


def backwards(path):
    """A transcript's entries, newest first, without reading all of a long one."""
    with open(path, "rb") as source:
        left, rest = source.seek(0, 2), b""
        while left:
            size = min(left, 1 << 20)
            left -= size
            source.seek(left)
            first, *lines = (source.read(size) + rest).split(b"\n")
            rest = first
            for line in reversed(lines if left else [first, *lines]):
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue  # Blank, or still being written.
                if isinstance(entry, dict):
                    yield entry


def seconds(stamp):
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def latest(entries):
    """Whether the turn has ended or a tool is running, and when the worker was
    last given something to do. Only Claude Code records the end of a turn."""
    newest, calls, done, ended = None, set(), set(), None
    for entry in entries:
        if entry.get("subtype") == "turn_duration" and ended is None:
            ended = True
        # Mail or a prompt that reached Claude Code during a turn.
        if (entry.get("attachment") or {}).get("type") == "queued_command":
            return bool(ended), bool(calls - done), seconds(entry["timestamp"])
        message = entry.get("message") or {}
        role, content = message.get("role"), message.get("content")
        blocks = [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []
        # Claude Code also logs copies of its requests, which aren't steps.
        if entry.get("isSidechain") or entry.get("type") not in STEPS:
            continue
        if ended is None:
            ended = message.get("stop_reason") == "end_turn"
        if role == "toolResult":  # Pi
            done.add(message["toolCallId"])
        elif role == "user" and any(b.get("type") == "tool_result" for b in blocks):
            done.update(b.get("tool_use_id") for b in blocks)  # Claude Code
        elif entry.get("type") == "assistant" or role == "assistant":
            # Claude Code writes one reply as several entries with the same ID.
            reply = message.get("id") or entry.get("id")
            newest = newest or reply
            if reply == newest:
                calls |= {b["id"] for b in blocks if b.get("type") in ("toolCall", "tool_use")}
        elif role == "user" or entry.get("type") == "custom_message":
            return bool(ended), bool(calls - done), seconds(entry["timestamp"])
    return bool(ended), bool(calls - done), 0


def transcript(fleet, sid):
    """A session that hasn't had its first reply may have no file yet."""
    token = sid.partition("_")[2]
    if fleet.is_pi(sid):
        found = list((fleet.state / "sessions").glob(f"*_{token}.jsonl"))
    else:
        home = Path(os.getenv("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        if not (home / "projects").is_dir():
            raise ValueError("No Claude Code transcripts")
        found = list((home / "projects").glob(f"*/{token}.jsonl"))
    return latest(backwards(max(found, key=os.path.getmtime))) if found else (False, False, 0)


def opencode(fleet, sid, active):
    def newest(kind):
        found = fleet.api(f"/{sid}/message?type={kind}&order=desc&limit=1")
        return found[0] if found else None

    if sid not in active:
        given = [m["time"]["created"] for m in map(newest, ("user", "synthetic")) if m]
        return "idle", max(given, default=0) / 1000
    if fleet.api(f"/{sid}/permission") or fleet.api(f"/{sid}/form"):
        return "prompt", 0
    content = (newest("assistant") or {}).get("content") or []
    running = any(
        part.get("type") == "tool" and part["state"]["status"] == "running"
        for part in content
    )
    return "Computing" if running else "Thinking", 0


def once(shared, key, look):
    """Look something up for all workers. A failure counts too, so a hang costs one wait."""
    if key not in shared:
        try:
            shared[key] = look()
        except errors as exc:
            shared[key] = exc
    if isinstance(shared[key], Exception):
        raise shared[key]
    return shared[key]


def tab_gone(block, shared):
    """True only if Rex says so. A tab with no session in it is worth a look."""
    if "rex hung" in shared:
        return False
    try:
        run = subprocess.run(
            ["rex", "block", "call", "-b", block, "process"],
            capture_output=True, text=True, timeout=10, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        shared["rex hung"] = True
        return False
    return run.returncode != 0 and "not found" in run.stderr


def activity(fleet, sid, shared):
    """What the session is doing, and when its last run was asked for."""
    if fleet.is_pi(sid):
        try:
            idle = fleet.pi_call(sid, "status")["idle"]
        except (FileNotFoundError, ConnectionRefusedError):
            return "offline", 0
    elif fleet.is_claude(sid):
        from claude_bridge import active

        listed = once(shared, "claude", lambda: active(fleet.cmd))
        state = listed.get(sid, "unknown" if None in listed else "offline")
        if state == "offline":
            return state, 0
        if state == "waiting":
            return "prompt", 0
        if state not in ("busy", "idle"):
            raise ValueError("Unknown Claude Code status")
        idle = state == "idle"
    else:
        return opencode(fleet, sid, once(shared, "opencode", lambda: fleet.api("/active")))
    ended, running, given = transcript(fleet, sid)
    if ended and not idle and fleet.is_claude(sid):
        return "ended", given  # Busy only with a background command or a subagent.
    return "idle" if idle else "Computing" if running else "Thinking", given


def process_name(command):
    """A program or script name. Never another argument, which can hold a secret."""
    words = command.split()
    name = os.path.basename(words[0]) if words else ""
    if re.fullmatch(RUNNERS, name) and len(words) > 1 and re.fullmatch(SCRIPT, words[1]):
        name = os.path.basename(words[1])
    return name if re.fullmatch(r"[\w.+-]{1,40}", name) else "a process"


def listening():
    """Processes that serve a port, or None if that can't be checked."""
    try:
        out = subprocess.run(
            ["lsof", "-nP", "-iTCP", "-sTCP:LISTEN", "-Fp"],
            capture_output=True, text=True, timeout=20, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return {int(line[1:]) for line in out.splitlines() if re.fullmatch(r"p\d+", line)}


def jobs():
    """Commands that outlived the turn that started them, by worker session.

    They inherit the worker's session ID. A harness runs each shell command in a
    process session of its own, whose leader is that shell. So if the leader has
    gone, the command ended and left this behind. Claude Code's own background
    commands keep their shell, which loads a shell snapshot. Any other leader
    still under another process is a helper, such as an MCP server. One that
    detached itself, or that serves a port, could be a job or a server: not sure.
    """
    flag = "E" if sys.platform == "darwin" else "e"  # Show each environment.
    out = subprocess.run(
        ["ps", "axww" + flag, "-o", "pid=,ppid=,command="],
        capture_output=True, text=True, errors="replace", timeout=20, check=True,
    ).stdout
    parents, groups, shells = {}, {}, set()
    for line in out.splitlines():
        pid, parent, command = (line.split(None, 2) + [""])[:3]
        parents[int(pid)] = int(parent)
        if "/shell-snapshots/" in command:
            shells.add(int(pid))
        owner = re.findall(
            r" REX_FLEET_(?:PI|CLAUDE)_SESSION=((?:pi|claude)_[0-9a-f-]{36})(?= |$)", command
        )
        if owner and "claude_bridge.py" not in command:  # Fleet's own hook.
            try:
                leader = os.getsid(int(pid))
            except OSError:
                continue  # It ended meanwhile.
            groups.setdefault((owner[-1], leader), []).append((int(pid), command))
    found, serving = {}, None
    for (owner, leader), members in sorted(groups.items()):
        sure = leader not in parents or leader in shells
        if not sure and parents[leader] != 1:
            continue
        if sure:
            serving = listening() if serving is None else serving
            sure = serving is not None and not serving & {pid for pid, _ in members}
        name = process_name(min(members)[1])
        if sure or owner not in found:
            found[owner] = sure, name
    return found


def sort_out(fleet, row, shared):
    """The group a worker belongs in and why, or None if it's closed."""
    sid, block = row["sid"], row["block"]
    try:
        state, given = activity(fleet, sid, shared)
    except errors:
        return None if tab_gone(block, shared) else ("Unknown", "can't read it")
    if state == "offline":
        return None if tab_gone(block, shared) else ("Unknown", "its session isn't answering")
    if state == "prompt":
        return "Blocked", PROMPT
    if state not in ("idle", "ended"):
        return state, ""
    if not (fleet.is_pi(sid) or fleet.is_claude(sid)) and tab_gone(block, shared):
        return None  # OpenCode keeps a session without its tab.
    if fleet.db.execute("SELECT 1 FROM preclosed WHERE sid=? AND block=?", (sid, block)).fetchone():
        return "Idle", "ready to close"
    note = fleet.db.execute(
        "SELECT * FROM waits WHERE sid=? AND block=? AND since>=?", (sid, block, given)
    ).fetchone()
    # Mail held by send --later hasn't reached the worker until it's due or read.
    mail = fleet.db.execute(
        """SELECT max(id) AS newest,
                  max(CASE WHEN opened IS NULL THEN at END) AS unread FROM (
             SELECT id,opened,coalesce(due,CAST(strftime('%s',created) AS REAL)) AS at
             FROM messages LEFT JOIN later ON mail=id WHERE recipient=?)
           WHERE opened IS NOT NULL OR at<=?""",
        (sid, time.time()),
    ).fetchone()
    if note and (mail["newest"] or 0) <= note["mail"]:
        return note["kind"], note["reason"]
    if mail["unread"] and time.time() - mail["unread"] < 60:
        return "Thinking", "mail on its way"
    try:
        sure, name = once(shared, "jobs", jobs).get(sid, (False, None))
    except errors:
        sure, name = False, None
        if state == "idle":
            return "Idle", "can't check for background jobs"
    if sure:
        return "Computing", name
    if name:
        return "Idle", f"{name} still running"
    if state == "ended":
        return "Thinking", ""  # Claude Code says it's busy, such as with a subagent.
    return "Idle", "unread mail" if mail["unread"] else "no reason recorded"


def setting(fleet, key, default):
    row = fleet.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def show(fleet):
    groups, shared = {name: [] for name in GROUPS}, {}
    short = setting(fleet, "short", "")
    for row in fleet.db.execute(
        "SELECT * FROM workers WHERE name!='coordinator' AND block IS NOT NULL ORDER BY rowid"
    ).fetchall():
        if result := sort_out(fleet, row, shared):
            name = row["name"].removeprefix(short + "-") if short else row["name"]
            groups[result[0]].append((name, result[1]))
    now = time.strftime("%I:%M %p").lstrip("0")
    print(f"**{setting(fleet, 'emoji', '🦎')} Workers** ({now})")
    for group, members in groups.items():
        if group == "Unknown" and not members:
            continue
        head = f"- **{group} {len(members)}"
        if group == "Blocked" and members:
            print(head + ":**")
            reasons = {}
            for name, why in members:
                reason, _, detail = why.partition(": ")
                reasons.setdefault(reason, []).append((name, detail))
            # What waits for the person comes first.
            for reason in sorted(reasons, key=lambda r: r.lower() != "you"):
                print(f"  - **{reason}:** {names(reasons[reason])}")
        else:
            print(head + (f":** {names(members)}" if members else "**"))


def names(members):
    return ", ".join(f"{name} ({why})" if why else name for name, why in members)


def line(fleet, emoji=None, short=None):
    if emoji is None and short is None:
        return show(fleet)
    if emoji is not None and (not 0 < len(emoji) <= 8 or re.search(r"[\x00-\x7f\s]", emoji)):
        raise SystemExit("Use one emoji")
    if short is not None and not re.fullmatch(r"([a-z][a-z0-9]{0,15})?", short := short.lower()):
        raise SystemExit("Use the letters before the hyphen, such as app, or '' for full names")
    with fleet.ownership_lock():
        if not fleet.me or fleet.myself() != "coordinator":
            raise SystemExit("Only the coordinator can change the workers line")
        for key, value in (("emoji", emoji), ("short", short)):
            if value is not None:
                fleet.db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, value))
    show(fleet)


def wait(fleet, name, reason=None, computing=False):
    reason = re.sub(r"\s*:$", "", (reason or "").strip())
    reason = re.sub(r"^you$", "You", reason, flags=re.IGNORECASE)
    reason = re.sub(r"^you:\s*", "You: ", reason, flags=re.IGNORECASE)
    if len(reason) > 80 or not reason.isprintable():
        raise SystemExit("Use a reason of up to 80 characters on one line")
    if re.search(r"[*`\[\]<>\\]|^[:#]", reason):
        raise SystemExit("Use plain words: no Markdown or links, and no colon at the start")
    if computing and not reason:
        raise SystemExit("Say what it's waiting for")
    with fleet.ownership_lock():
        if fleet.myself() != "coordinator":
            raise SystemExit("Only the coordinator records why a worker waits")
        row = fleet.worker(name)
        if row["name"] == "coordinator" or not row["block"]:
            raise SystemExit("Choose a worker with an open tab")
        fleet.db.execute("DELETE FROM waits WHERE sid=?", (row["sid"],))
        if reason:
            fleet.db.execute(
                """INSERT INTO waits SELECT ?1,?2,?3,?4,?5,coalesce(max(id),0)
                   FROM messages WHERE recipient=?1""",
                (row["sid"], row["block"], "Computing" if computing else "Blocked", reason, time.time()),
            )
    print(f"{row['name']}: {reason}. This lapses when it next gets work." if reason else f"Cleared {row['name']}")
