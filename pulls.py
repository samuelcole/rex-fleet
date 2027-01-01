# SPDX-License-Identifier: Apache-2.0
"""Fleet-local ownership of open GitHub pull requests. No GitHub writes."""

import json
import re
import subprocess
import time
from datetime import datetime


def repository(value):
    if not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", value
    ) or value.split("/")[1] in (".", ".."):
        raise ValueError("Use OWNER/REPO on github.com")
    return value.lower()


def reference(value):
    repo, _, number = value.partition("#")
    if not re.fullmatch("[1-9][0-9]{0,17}", number):
        raise ValueError("Use OWNER/REPO#NUMBER")
    return repository(repo), int(number)


def github(endpoint, query):
    # Never put PR text into mail. One JSON value per page; check gh's exit
    # status before accepting any output (including a partial last page).
    return subprocess.check_output(
        [
            "gh",
            "api",
            "--hostname",
            "github.com",
            "--paginate",
            endpoint,
            "--jq",
            query,
        ],
        timeout=60,
        text=True,
        stderr=subprocess.DEVNULL,
    ).splitlines()


def inventory(repo):
    found, pages = scan(repo, "desc")
    # Offset pagination can skip a PR when an earlier page shrinks. Compare
    # from the other end, including when the first page is exactly full.
    if pages > 1 or len(found) >= 100:
        again, _ = scan(repo, "asc")
        if found != again:
            raise ValueError("Changing pull request list; retry")
    return found


def scan(repo, direction):
    pages = github(
        f"repos/{repo}/pulls?state=open&per_page=100&sort=created&direction={direction}",
        "map({number,draft})|@json",
    )
    if not pages:
        raise ValueError("No GitHub response")
    found = {}
    for line in pages:
        page = json.loads(line)
        if not isinstance(page, list):
            raise TypeError("Expected a list of pull requests")
        for item in page:
            if (
                not isinstance(item, dict)
                or type(item.get("number")) is not int
                or item["number"] <= 0
                or type(item.get("draft")) is not bool
                or item["number"] in found
            ):
                raise ValueError("Invalid or changing pull request list; retry")
            found[item["number"]] = item["draft"]
    return found, len(pages)


def manager(f):
    if f.worker("coordinator")["sid"] != f.me:
        raise SystemExit("Only the current coordinator manages PR ownership")


def live(f, row):
    if not row or not row["block"]:
        return False
    sid = row["sid"]
    try:
        if f.is_pi(sid):
            reply = f.pi_call(sid, "status")
            return isinstance(reply, dict) and isinstance(reply.get("idle"), bool)
        # OpenCode's session API doesn't bind a session to a running tab.
        if not f.is_claude(sid):
            return False
        child = f.cmd("rex", "block", "call", "-b", row["block"], "process")["child"]
        if not child or not child.get("pid"):
            return False
        return any(
            item.get("sessionId") == sid[7:] and item.get("pid") == child["pid"]
            for item in f.cmd("claude", "agents", "--json")
        )
    except (
        OSError,
        ValueError,
        KeyError,
        AttributeError,
        TypeError,
        subprocess.SubprocessError,
    ):
        return False


def revision(f):
    row = f.db.execute("SELECT revision FROM pr_revision WHERE id=1").fetchone()
    return row[0] if row else 0


def begin_change(f, expected=None):
    # Inside ownership_lock. Even a release with no existing owner must
    # invalidate an in-flight assignment verified before the PR closed.
    manager(f)
    current = revision(f)
    if expected is not None and expected != current:
        raise SystemExit("PR tracking changed during verification; retry")
    f.db.execute("INSERT OR REPLACE INTO pr_revision VALUES(1,?)", (current + 1,))


def track(f, repos):
    with f.ownership_lock():
        begin_change(f)
        for repo in repos:
            f.db.execute(
                "INSERT OR IGNORE INTO pr_repos VALUES(?)", (repository(repo),)
            )
    print("Run pr-check and use pr-own for each uncovered PR, including drafts.")


def tracked(f):
    return tuple(r[0] for r in f.db.execute("SELECT repo FROM pr_repos ORDER BY repo"))


def own(f, name, refs):
    manager(f)
    row = f.worker(name)
    if not (f.is_pi(row["sid"]) or f.is_claude(row["sid"])):
        raise SystemExit(
            "Cannot verify OpenCode session identity; use a Pi or Claude Code owner"
        )
    expected = revision(f)
    assignments = [reference(ref) for ref in refs]
    repos = tracked(f)
    for repo, number in assignments:
        if repo not in repos:
            raise SystemExit(f"Run pr-track {repo} first")
        try:
            state = github(f"repos/{repo}/pulls/{number}", ".state")
        except (OSError, ValueError, subprocess.SubprocessError):
            state = None
        if state != ["open"]:
            raise SystemExit(
                f"Cannot verify {repo}#{number} is open; check the PR and gh access"
            )
    if not live(f, row):
        raise SystemExit(
            "Cannot verify an open session; check status or attach it first"
        )
    with f.ownership_lock():
        begin_change(f, expected)
        if tuple(row) != tuple(f.worker(name)):
            raise SystemExit("Session changed; retry")
        for repo, number in assignments:
            # A relay never follows a transfer, even if ownership moves back.
            f.db.execute(
                "UPDATE merge_quotes SET canceled=CURRENT_TIMESTAMP "
                "WHERE repo=? AND number=? AND canceled IS NULL",
                (repo, number),
            )
            # Handover changes responsibility, not the worker's open-PR history.
            f.db.execute(
                "INSERT OR IGNORE INTO pr_work VALUES(?,?,?)",
                (repo, number, row["name"]),
            )
            f.db.execute("DELETE FROM preclosed WHERE sid=?", (row["sid"],))
            # The coordinator role follows an explicit shift or handover. A
            # worker remains bound to the original session, not a reused label.
            f.db.execute(
                "INSERT OR REPLACE INTO pr_owners VALUES(?,?,?,?)",
                (
                    repo,
                    number,
                    row["name"],
                    None if row["name"] == "coordinator" else row["sid"],
                ),
            )
    print("Owner:", row["name"], *refs)


def release(f, ref):
    manager(f)
    repo, number = reference(ref)
    expected = revision(f)
    if github(f"repos/{repo}/pulls/{number}", ".state") != ["closed"]:
        raise SystemExit("Still open or unverified; transfer it with pr-own instead")
    with f.ownership_lock():
        begin_change(f, expected)
        f.db.execute(
            "INSERT OR IGNORE INTO pr_released SELECT repo,number,name FROM pr_work"
            " WHERE repo=? AND number=?",
            (repo, number),
        )
        f.db.execute(
            "UPDATE merge_quotes SET canceled=CURRENT_TIMESTAMP "
            "WHERE repo=? AND number=? AND canceled IS NULL",
            (repo, number),
        )
        f.db.execute("DELETE FROM pr_owners WHERE repo=? AND number=?", (repo, number))
        f.db.execute("DELETE FROM pr_work WHERE repo=? AND number=?", (repo, number))


def guard(f, name):
    # Inside manage's ownership lock. No network calls or implicit releases.
    refs = [
        f"{r}#{n}"
        for r, n in f.db.execute(
            "SELECT repo,number FROM pr_work WHERE name=?", (name,)
        )
    ]
    if refs:
        raise SystemExit(
            "Open or unverified PRs; confirm closure with pr-release first: "
            + " ".join(refs)
        )


def recorded(f, name):
    """Every PR ever linked to this worker, including released ones."""
    return f.db.execute(
        """SELECT repo,number FROM pr_work WHERE name=?
           UNION SELECT repo,number FROM pr_released WHERE name=? ORDER BY 1,2""",
        (name, name),
    ).fetchall()


def merged(refs):
    """Which of these PRs merged, and when the last did. None if any is open."""
    found, times = [], []
    for repo, number in refs:
        [line] = github(f"repos/{repo}/pulls/{number}", "[.state,.merged_at]|@json")
        state, when = json.loads(line)
        if state == "open":
            return None
        if state != "closed":
            raise ValueError("Unexpected pull request state")
        if when:
            when = datetime.fromisoformat(when.replace("Z", "+00:00"))
            times.append(when.timestamp())
            found.append((repo, number))
    return (found, max(times)) if found else None


def inspect(f):
    manager(f)
    expected = revision(f)
    repos = tracked(f)
    if not repos:
        raise SystemExit("Run pr-track OWNER/REPO first")
    problems, report, statuses = [], [], {}
    for repo in repos:
        try:
            opened = inventory(repo)
        except (TypeError, ValueError, OSError, subprocess.SubprocessError):
            problems.append(
                f"{repo}: cannot verify GitHub inventory; check gh access and retry"
            )
            continue
        owners = {
            n: (name, sid)
            for n, name, sid in f.db.execute(
                "SELECT number,name,sid FROM pr_owners WHERE repo=?", (repo,)
            )
        }
        for n, draft in sorted(opened.items()):
            label = f"{repo}#{n}" + (" (draft)" if draft else "")
            if n not in owners:
                problems.append(label + ": no owner")
                continue
            name, sid = owners[n]
            if name not in statuses:
                row = f.db.execute(
                    "SELECT * FROM workers WHERE name=?", (name,)
                ).fetchone()
                statuses[name] = row["sid"] if live(f, row) else None
            current = statuses[name]
            if not current or (name != "coordinator" and current != sid):
                problems.append(f"{label}: {name} not verified open")
            else:
                report.append(f"{label}: {name} {current}")
        for n in sorted(owners.keys() - opened.keys()):
            report.append(f"{repo}#{n}: not listed; confirm with pr-release")
    manager(f)
    if revision(f) != expected:
        return [], ["PR tracking changed during inspection; retry pr-check"]
    return report, problems


def check(f):
    report, problems = inspect(f)
    for line in report + problems:
        print(line)
    if problems:
        raise SystemExit(
            "PR coverage incomplete; resolve the reported problems and retry pr-check"
        )
    print("All listed open PRs have open sessions.")


def watch(f):
    previous = None
    while True:
        _, problems = inspect(f)
        if problems and problems != previous:
            f.send(
                "coordinator",
                "PR coverage alert (not approval). Run pr-check.\n"
                + "\n".join(problems)[:3800],
            )
        previous = problems
        time.sleep(300)
