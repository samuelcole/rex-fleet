# SPDX-License-Identifier: Apache-2.0
"""Start a fleet after a restart, and keep its watchers running."""

import calendar
import fcntl
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import doctor
import fleet
import sweep

here = Path(__file__).resolve()
tick = 15  # seconds between the keeper's checks
patience = 60  # seconds to wait for the coordinator to answer
settle = 300  # a watcher that ends sooner than this has failed
pause = 60  # seconds from one start of a watcher to the next
grace = 3  # seconds for a broken watcher to fail before start looks
title = "Startup checkup (not approval)."
example = '{"watchlist": "/full/path/to/active-tickets.txt"}'


def config():
    """What to run. Always this one private file, never a path from mail or a project."""
    path = fleet.state / "start.json"
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise ValueError(
            f"Create {path} first, such as {example}. See docs/start.md"
        ) from None
    if path.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise ValueError(
            f"{path} must be your own file, not a link, and writable only by you"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise ValueError(f"{path} isn't valid JSON: {exc}") from exc
    if not isinstance(data, dict) or set(data) - {
        "model",
        "watchlist",
        "watchers",
        "checks",
    }:
        raise ValueError(f"{path}: use only model, watchlist, watchers and checks")
    model = data.setdefault("model", None)
    if model is not None and (not isinstance(model, str) or not model):
        raise ValueError(f"{path}: model must be text, as status shows it")
    for part in ("watchers", "checks"):
        group = data.setdefault(part, {})
        if not isinstance(group, dict) or not all(
            isinstance(command, list)
            and command
            and all(isinstance(arg, str) and "\0" not in arg for arg in command)
            for command in group.values()
        ):
            raise ValueError(
                f'{path}: each of the {part} needs a list, such as ["df", "-h", "/"]'
            )
    for name in data["watchers"]:
        if not re.fullmatch("[a-z][a-z0-9-]{0,31}", name):
            raise ValueError(f"{path}: use lowercase letters, digits and hyphens: {name}")
    listed = data.setdefault("watchlist", None)
    if listed is not None:
        if not isinstance(listed, str) or not Path(listed).is_absolute():
            raise ValueError(f"{path}: watchlist must be a full path")
        if not Path(listed).is_file():
            raise ValueError(f"No watchlist at {listed}. Create it; it can be empty")
        if "sweep" in data["watchers"]:
            raise ValueError(f"{path}: watchlist already runs sweep; rename that watcher")
        data["watchers"]["sweep"] = [
            sys.executable,
            str(here.with_name("sweep.py")),
            listed,
            "--minutes",
            "2160",
            "--send",
        ]
    return data


# Records. Each watcher leads a process group of its own, which its children join. Fleet
# saves the group's number, and the ID and start time of each process in it. A number
# alone could belong to something unrelated by now.

known = {}  # name: (group, {pid: start time}), for groups this process looks after
# Groups led by the keeper or by its own child. A child that ended isn't gone until the
# keeper waits for it, so its number can't be used again, whatever ps says.
own = set()


def record(name):
    return fleet.state / f"{name}.pid"


def group(number):
    """The start time of each process in a group, and which have ended."""
    try:
        out = subprocess.run(
            ["ps", "-axo", "pid=,pgid=,stat=,lstart="],
            env={**os.environ, "TZ": "UTC", "LC_ALL": "C"},
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        ).stdout
    except subprocess.SubprocessError as exc:
        raise OSError(f"Can't list processes: {type(exc).__name__}") from exc
    found, ended = {}, set()
    for line in out.splitlines():
        pid, pgid, stat, began = line.split(None, 3)
        if int(pgid) == number:
            when = time.strptime(began.strip(), "%a %b %d %H:%M:%S %Y")
            found[int(pid)] = calendar.timegm(when)
            if stat.startswith("Z"):
                ended.add(int(pid))
    return found, ended


def running(name):
    """The live processes of a watcher. Raises if that can't be told."""
    if name in known:
        number, saved = known[name]
    else:
        try:
            number, pairs = json.loads(record(name).read_text())
        except FileNotFoundError:
            return set()
        saved = dict(pairs)
    found, ended = group(number)
    if name in own:
        if number not in found:
            raise OSError(f"ps left out {number}")
    # One process still there shows that the group is the same one. Linux can report
    # a start time a second out.
    elif not any(abs(found.get(pid, 0) - began) <= 2 for pid, began in saved.items()):
        return set()
    if name in known:
        known[name] = (number, found)
    return set(found) - ended


def remember(name, number):
    """Note one of our own groups, or what's in it now."""
    if name not in known:
        known[name] = (number, {})
        own.add(name)
    try:
        running(name)
    except OSError as exc:
        say(name, "can't be checked:", exc)
        return
    text = json.dumps([number, sorted(known[name][1].items())])
    path = record(name)
    try:
        if not path.exists() or path.read_text() != text:
            draft = path.with_suffix(".new")
            draft.write_text(text)
            draft.replace(path)
    except OSError as exc:  # such as a full disk; the next check tries again
        say(name, "can't be recorded:", exc)


def end(name):
    """Stop a watcher and its children. False if some won't stop, or can't be checked."""

    def alive():
        try:
            return running(name)
        except OSError:
            if name in own:
                return True  # Without ps, still safe to signal.
            raise

    try:
        if name not in known and record(name).exists():
            number, pairs = json.loads(record(name).read_text())
            known[name] = (number, dict(pairs))
        for sign in (signal.SIGTERM, signal.SIGKILL):
            if not alive():
                break
            try:
                os.killpg(known[name][0], sign)
            except (ProcessLookupError, PermissionError):
                pass  # It just ended.
            wait_until(lambda: not alive(), 5)
        if alive():
            return False
        known.pop(name, None)
        own.discard(name)
        record(name).unlink(missing_ok=True)
        return True
    except (OSError, ValueError) as exc:
        say(name, "can't be checked:", exc)
        return False


def wait_until(check, seconds):
    end = time.monotonic() + seconds
    while not (found := check()) and time.monotonic() < end:
        time.sleep(0.1)
    return found


def free(path):
    """Whether no keeper is running."""
    if not path.exists():
        return True
    with path.open("a") as lock:
        try:
            # Shared, so that two of these checks never mistake each other for a keeper.
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True


def say(*text):
    line = " ".join(map(str, (time.strftime("%F %T"), *text))) + "\n"
    try:
        os.write(1, line.encode())
    except OSError:
        pass  # A full disk mustn't stop the watcher that would report it.


def environment(sid):
    env = {
        key: value
        for key, value in os.environ.items()
        if key != "OPENCODE_SESSION_ID" and not key.startswith("REX_FLEET_")
    }
    kind = "CLAUDE" if fleet.is_claude(sid) else "PI"
    return {**env, "REX_FLEET": fleet.fleet_name, f"REX_FLEET_{kind}_SESSION": sid}


def owner():
    """The coordinator, and whether a shift is waiting to be accepted."""
    uri = (fleet.state / "fleet.sqlite3").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
        return db.execute(
            """SELECT sid,(SELECT count(*) FROM shifts WHERE started IS NULL)
               FROM workers WHERE name='coordinator'"""
        ).fetchone() or (None, 0)


class Keeper:
    def __init__(self):
        self.children = {}  # name: [process, command, coordinator, start time]
        self.failures = {}
        self.problem = None
        self.config = {"watchers": {}}

    def check(self):
        try:
            sid, pending = owner()
            self.config = config()
            problem = None
        except (OSError, ValueError, sqlite3.Error) as exc:
            # Keep what's running. A half-written file mustn't stop it.
            problem = str(exc)
        if problem != self.problem:
            say(problem or "Problem solved")
            self.problem = problem
        if problem:
            return
        wanted = {"watch-" + name: run for name, run in self.config["watchers"].items()}
        for name, (process, command, manager, _) in list(self.children.items()):
            if manager != sid or wanted.get(name) != command:
                say(name, "stopping: new coordinator or settings")
                if self.finish(name, process):
                    del self.children[name]
                    self.failures.pop(name, None)
        for name in recorded() - set(self.children) - set(wanted):
            end(name)  # left by a keeper that was killed
        if sid and not pending:  # Watchers stop by themselves for a pending shift.
            for name, command in wanted.items():
                try:
                    self.watch(name, command, sid)
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    say(name, "can't be checked:", exc)

    def finish(self, name, process):
        """End what's left of a watcher, then collect it, which frees its number."""
        try:
            if end(name):
                if process:
                    process.wait(5)
                return True
        except subprocess.TimeoutExpired:
            pass
        say(name, "won't stop, so not starting another")
        return False

    def watch(self, name, command, sid):
        now = time.monotonic()
        if name in self.children:
            process, _, _, started = self.children[name]
            if process:
                if process.pid in running(name):
                    remember(name, process.pid)
                    if now - started >= settle:
                        self.failures.pop(name, None)
                    return
                if not self.finish(name, process):
                    return
                self.children[name][0] = None
                say(name, "ended with", process.returncode)
                self.failed(name, sid, now - started)
            if now - started < pause:
                return
        if not end(name):  # left by a keeper that was killed
            return
        log = fleet.state / f"{name}.log"
        try:
            if log.exists() and log.stat().st_size > 1_000_000:
                log.replace(log.with_suffix(".log.1"))
            out = log.open("a")
        except OSError as exc:
            say(name, "has no log:", exc)
            out = open(os.devnull, "a")
        self.children[name] = [None, command, sid, now]
        with out:
            try:
                process = subprocess.Popen(
                    ["sh", "-c", 'read -r _ && exec "$@" </dev/null', "sh", *command],
                    cwd=fleet.state,
                    env=environment(sid),
                    stdin=subprocess.PIPE,
                    stdout=out,
                    stderr=out,
                    start_new_session=True,
                )
            except OSError as exc:
                say(name, "can't start:", exc)
                self.failed(name, sid, 0)
                return
        self.children[name][0] = process
        # It waits to be recorded before it runs the command. If the keeper is killed
        # first, or ps fails, it reads nothing and exits.
        with process.stdin as gate:
            remember(name, process.pid)
            if known[name][1]:
                gate.write(b"\n")
                say(name, "started, pid", process.pid)

    def failed(self, name, sid, age):
        self.failures[name] = self.failures.get(name, 0) + 1 if age < settle else 0
        if self.failures[name] == 3:
            self.mail(name, sid)

    def mail(self, name, sid):
        text = (
            f"Watcher {name.removeprefix('watch-')} keeps stopping (not approval). Fleet is "
            f"still retrying it. Read {fleet.state / name}.log, and {fleet.state / 'keeper.log'}."
        )
        try:
            subprocess.run(
                [sys.executable, str(here.with_name("fleet.py")), "--fleet"]
                + [fleet.fleet_name, "send", "--later", "coordinator", text],
                env=environment(sid),
                timeout=60,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            say("couldn't mail the coordinator:", type(exc).__name__)


def keep():
    """The background process. Only one runs per fleet."""
    stopping = []
    for sign in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sign, lambda *_: stopping.append(1))
    path = fleet.state / "keeper.lock"
    with path.open("a") as lock:

        def held():
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            return True

        # Status holds the lock for an instant, so try for a moment.
        if not wait_until(held, 2):
            return
        say("keeper started, pid", os.getpid())
        keeper = Keeper()
        try:
            remember("keeper", os.getpid())  # so that watchers-stop can find it
            while not stopping:
                keeper.check()
                remember("keeper", os.getpid())
                try:
                    os.utime(path)
                except OSError as exc:
                    say("keeper can't show that it's running:", exc)
                wait_until(lambda: stopping, tick)
        finally:
            stop_watchers()
            say("keeper stopped")


def recorded():
    return {path.stem for path in fleet.state.glob("watch-*.pid")}


def stop_watchers():
    """Returns those that won't stop."""
    names = recorded() | {name for name in known if name.startswith("watch-")}
    return [name.removeprefix("watch-") for name in sorted(names) if not end(name)]


# Commands


def tab(block):
    """The process in a Rex tab, or {} if there's none, or no such tab."""
    result = subprocess.run(
        ["rex", "--autostart=false", "block", "call", "-b", block, "process"],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if result.returncode:
        if f'"{block}" not found' in result.stderr:
            return {}
        raise OSError(f"Rex can't check tab {block}: {result.stderr.strip()[:200]}")
    return json.loads(result.stdout).get("child") or {}


def presence(row):
    """How the coordinator is: running, offline or what's unclear about it."""
    try:
        if sweep.mode(row["sid"]) != "offline":
            return "running"
        if not row["block"]:
            return "offline"
        # A tab waiting at a trust or sign-in prompt isn't a session yet. Don't open a
        # second one. A tab that Rex brought back with only a shell doesn't count.
        child = tab(row["block"])
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError) as exc:
        return f"unclear ({exc or type(exc).__name__})"
    names = {Path(str(child.get(key))).name for key in ("name", "argv0", "invoked_path")}
    if names & {"pi", "claude"}:
        return f"unclear (tab {row['block']} is open but not answering; look there)"
    return "offline"


def model_of(sid):
    try:
        status = (
            fleet.native_status(sid)
            if fleet.is_claude(sid)
            else fleet.pi_call(sid, "status")
        )
        return status.get("model")
    except (OSError, ValueError, AttributeError):
        return None


def inspect(settings):
    """Lines that describe the fleet, and what's missing from it."""
    row = fleet.worker("coordinator")
    state = presence(row)
    lines, missing = [f"Coordinator: {state}"], []
    if state != "running":
        missing.append("coordinator")
    path = fleet.state / "keeper.lock"
    if free(path):
        missing.append("keeper")
        lines.append("Keeper: NOT running, so nothing restarts a watcher. Run start")
    elif time.time() - path.stat().st_mtime > tick * 8:
        missing.append("keeper")
        lines.append("Keeper: NOT responding. Run watchers-stop, then start")
    else:
        lines.append("Keeper: running")
    for name in sorted(settings["watchers"]):
        up = running("watch-" + name)
        if not up:
            missing.append(name)
        log = fleet.state / f"watch-{name}.log"
        lines.append(f"Watcher {name}: " + ("running" if up else f"NOT running; see {log}"))
    if owner()[1]:
        lines.append("A shift is pending. Watchers wait until it's accepted or cancelled")
    return lines, missing


def checkup(settings):
    """What a coordinator should know after a start. Reads only."""
    lines, missing = inspect(settings)
    row = fleet.worker("coordinator")
    model, expected = model_of(row["sid"]), settings["model"]
    if not model:
        lines.append(f"Model: unknown; expected {expected or 'any'}")
    elif expected and model != expected:
        missing.append("model")
        lines.append(
            f"Model: WRONG, {model} instead of {expected}. "
            "Ask the person to change it with /model"
        )
    else:
        lines.append(f"Model: {model}" + (" as expected" if expected else ""))
    if settings["watchlist"]:
        offline = []
        for name in sorted(sweep.watched(Path(settings["watchlist"]))):
            ticket = fleet.db.execute(
                "SELECT sid,block FROM workers WHERE name=?", (name,)
            ).fetchone()
            try:
                if not ticket:
                    offline.append(f"{name} (not in this fleet)")
                elif not ticket["block"] or sweep.mode(ticket["sid"]) == "offline":
                    offline.append(name)
            except (OSError, ValueError):
                offline.append(f"{name} (unclear)")
        lines.append("Watched tickets offline: " + (", ".join(offline) or "none"))
    unread = fleet.db.execute(
        "SELECT count(*) FROM messages WHERE recipient=? AND opened IS NULL",
        (row["sid"],),
    ).fetchone()[0]
    lines.append(f"Unread coordinator mail before this: {unread}")
    for name, command in settings["checks"].items():
        try:
            output = subprocess.run(
                command,
                cwd=fleet.state,
                env=environment(row["sid"]),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=20,
                check=True,
            ).stdout.strip()
        except (OSError, ValueError, subprocess.SubprocessError):
            missing.append(name)
            output = "FAILED"
        lines.append(f"{name}: {output[:500] or 'ok'}")
    return lines, missing


def reopen(row):
    if not doctor.check_rex():
        return False
    try:
        if fleet.is_claude(row["sid"]):
            fleet.claude_resume(expected_sid=row["sid"])
        else:
            fleet.pi_resume(expected_sid=row["sid"])
    except (OSError, ValueError, SystemExit, subprocess.SubprocessError) as exc:
        print("The coordinator didn't open:", exc, file=sys.stderr)
        return False
    return bool(
        wait_until(lambda: presence(fleet.worker("coordinator")) == "running", patience)
    )


def start():
    settings = config()
    row = fleet.worker("coordinator")
    if not (fleet.is_pi(row["sid"]) or fleet.is_claude(row["sid"])):
        raise SystemExit("start needs a Pi or Claude Code coordinator")
    # A second start waits here, then finds everything running.
    with (fleet.state / "start.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        row = fleet.worker("coordinator")
        changed = False
        path = fleet.state / "keeper.lock"
        if free(path):
            changed = True
            with (fleet.state / "keeper.log").open("a") as log:
                subprocess.Popen(
                    [sys.executable, str(here), fleet.fleet_name],
                    cwd=fleet.state,
                    env=environment(row["sid"]),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,  # closing this tab doesn't stop it
                )
            names = settings["watchers"]
            wait_until(
                lambda: not free(path) and all(running("watch-" + n) for n in names), 10
            )
            time.sleep(grace)
        if presence(row) == "offline":
            changed = True
            reopen(row)
        lines, missing = checkup(settings)
        print("\n".join(lines))
        if changed:
            mail(lines)
        else:
            print("Nothing needed starting, so no mail sent.")
    return 1 if missing else 0


def mail(lines):
    row = fleet.worker("coordinator")
    fleet.me = row["sid"]
    text = "\n".join(
        [
            title,
            *lines,
            "Read unread mail and your handoff. Reopen only the workers you need.",
        ]
    )
    # Pi collects held mail when it opens. It never hears about other missed mail.
    up = presence(row) == "running"
    if (
        not up
        and fleet.db.execute(
            """SELECT 1 FROM messages WHERE sender=? AND recipient=? AND opened IS NULL
               AND substr(body,1,?)=?""",
            (row["sid"], row["sid"], len(title), title),
        ).fetchone()
    ):
        print("An earlier checkup is still waiting for it, so no mail sent.")
        return
    later = fleet.is_pi(row["sid"]) and not up
    try:
        fleet.send("coordinator", text[:8000], later=later)
    except (OSError, ValueError) as exc:
        print("Checkup stored, but the coordinator wasn't told:", exc, file=sys.stderr)


def watchers():
    lines, missing = inspect(config())
    print("\n".join(lines))
    return 1 if missing else 0


def stop():
    path = fleet.state / "keeper.lock"
    if not free(path):
        found = wait_until(lambda: running("keeper"), 5)
        pid = json.loads(record("keeper").read_text())[0] if found else None
        if pid not in found:
            raise SystemExit("Can't tell which process is the keeper. Try again")
        os.kill(pid, signal.SIGTERM)
        # It stops each watcher first, which can take ten seconds.
        if not wait_until(lambda: free(path), 60):
            raise SystemExit(f"The keeper won't stop; see {fleet.state / 'keeper.log'}")
    record("keeper").unlink(missing_ok=True)
    left = stop_watchers()
    if left:
        raise SystemExit("Still running: " + ", ".join(left))
    print("The keeper and watchers are stopped. No tab was closed.")
    return 0


def main(name, action):
    os.umask(0o077)
    fleet.fleet_name = name
    fleet.state = fleet.registry(name, Path.home() / ".local/share/rex-fleet")
    if not (fleet.state / "fleet.sqlite3").exists():
        raise SystemExit(f"No fleet called {name}. Create it with pi-start or claude-start")
    if action == "keep":
        return keep()
    fleet.me = os.getenv("REX_FLEET_CLAUDE_SESSION") or os.getenv("REX_FLEET_PI_SESSION")
    with closing(sqlite3.connect(fleet.state / "fleet.sqlite3", timeout=30)) as fleet.db:
        fleet.db.row_factory = sqlite3.Row
        fleet.db.executescript(fleet.schema)
        if (
            action != "watchers"
            and fleet.me
            and fleet.me != fleet.worker("coordinator")["sid"]
            # As with pi-resume, another fleet's session may start this one.
            and (action == "watchers-stop" or os.getenv("REX_FLEET") == name)
        ):
            raise SystemExit("Ask the coordinator or the person to run this")
        try:
            return {"start": start, "watchers": watchers, "watchers-stop": stop}[action]()
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise SystemExit(str(exc)) from exc


if __name__ == "__main__":  # how start runs it in the background
    main(sys.argv[1], "keep")
