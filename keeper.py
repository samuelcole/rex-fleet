# SPDX-License-Identifier: Apache-2.0
"""Start a fleet after a restart, and keep its watchers running."""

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


# Locks. A watcher inherits its lock and holds it for life, so it can't be started
# twice, even if the keeper that started it was killed.


def lock_path(name):
    return fleet.state / f"watch-{name}.lock"


def free(path):
    if not path.exists():
        return True
    with path.open("a") as lock:
        try:
            # Shared, so that two of these checks never mistake each other for a holder.
            fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True


def wait_until(check, seconds):
    end = time.monotonic() + seconds
    while not (found := check()) and time.monotonic() < end:
        time.sleep(0.1)
    return found


def end(path):
    """Stop whatever holds this watcher's lock, and anything it started."""
    for sign in (signal.SIGTERM, signal.SIGKILL):
        if free(path):
            return True
        # Written under the lock, so the holder's own process group.
        pid = path.read_text().strip()
        if pid:
            try:
                os.killpg(int(pid), sign)
            except (ProcessLookupError, PermissionError):
                pass
        wait_until(lambda: free(path), 5)
    return free(path)


def say(*text):
    print(time.strftime("%F %T"), *text, flush=True)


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
        self.children = {}  # name: (process, command, coordinator, start time)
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
        wanted = self.config["watchers"]
        for name, (process, command, manager, _) in list(self.children.items()):
            if manager != sid or wanted.get(name) != command:
                say(name, "stopping: new coordinator or settings")
                if end(lock_path(name)):
                    if process:
                        process.wait()
                    del self.children[name]
                    self.failures.pop(name, None)
        if sid and not pending:  # Watchers stop by themselves for a pending shift.
            for name, command in wanted.items():
                self.watch(name, command, sid)

    def watch(self, name, command, sid):
        now = time.monotonic()
        if name in self.children:
            process, _, _, started = self.children[name]
            age = now - started
            if process and process.poll() is None:
                if age >= settle:
                    self.failures.pop(name, None)
                return
            if age < pause:
                return
            self.failures[name] = self.failures.get(name, 0) + 1 if age < settle else 0
            say(name, "ended with", process.returncode if process else "no process")
            if self.failures[name] == 3:
                self.mail(name, sid)
        path = lock_path(name)
        if not end(path):
            say(name, "an earlier copy won't stop, so not starting another")
            return
        log = path.with_suffix(".log")
        if log.exists() and log.stat().st_size > 1_000_000:
            log.replace(log.with_suffix(".log.1"))
        with path.open("a") as lock, log.open("a") as out:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return  # Someone is running the watchers command. Try next time.
            lock.truncate(0)
            process = None
            try:
                process = subprocess.Popen(
                    command,
                    cwd=fleet.state,
                    env=environment(sid),
                    stdin=subprocess.DEVNULL,
                    stdout=out,
                    stderr=out,
                    pass_fds=(lock.fileno(),),
                    start_new_session=True,
                )
            except OSError as exc:
                say(name, "can't start:", exc)
            else:
                lock.write(str(process.pid))
                say(name, "started, pid", process.pid)
        self.children[name] = (process, command, sid, now)

    def mail(self, name, sid):
        text = (
            f"Watcher {name} keeps stopping (not approval). Fleet is still retrying it. "
            f"Read {lock_path(name).with_suffix('.log')}, and {fleet.state / 'keeper.log'}."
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
        lock.truncate(0)
        lock.write(str(os.getpid()))
        lock.flush()
        say("keeper started, pid", os.getpid())
        keeper = Keeper()
        try:
            stop_watchers()  # left by a keeper that was killed
            while not stopping:
                keeper.check()
                os.utime(path)
                wait_until(lambda: stopping, tick)
        finally:
            stop_watchers()
            say("keeper stopped")


def stop_watchers():
    paths = sorted(fleet.state.glob("watch-*.lock"))
    return [path.stem.removeprefix("watch-") for path in paths if not end(path)]


# Commands


def presence(row):
    """How the coordinator is: running, offline or what's unclear about it."""
    try:
        if sweep.mode(row["sid"]) != "offline":
            return "running"
        if not row["block"]:
            return "offline"
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return f"unclear ({exc or type(exc).__name__})"
    # A tab waiting at a trust or sign-in prompt isn't a session yet. Don't open a
    # second one. A tab that Rex brought back with only a shell doesn't count.
    try:
        reply = fleet.cmd("rex", "block", "call", "-b", row["block"], "process")
        child = reply.get("child") or {}
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return "offline"  # The tab is gone.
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
        up = not free(lock_path(name))
        if not up:
            missing.append(name)
        log = lock_path(name).with_suffix(".log")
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
            output = doctor.run(*command)
        except ValueError:  # not text
            output = None
        if output is None:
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
                lambda: not free(path) and not any(free(lock_path(n)) for n in names), 10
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
            "Startup checkup (not approval).",
            *lines,
            "Read unread mail and your handoff. Reopen only the workers you need.",
        ]
    )
    # Pi collects held mail when it opens. It never hears about other missed mail.
    later = fleet.is_pi(row["sid"]) and presence(row) != "running"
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
        pid = wait_until(lambda: path.read_text().strip(), 2)
        if pid:
            os.kill(int(pid), signal.SIGTERM)
        # It stops each watcher first, which can take ten seconds.
        if not wait_until(lambda: free(path), 60):
            raise SystemExit(f"The keeper won't stop; see {fleet.state / 'keeper.log'}")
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
