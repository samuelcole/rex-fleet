# SPDX-License-Identifier: Apache-2.0
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import fleet
import review

CLAUDE = "Claude Opus 5.6 (Pi) <noreply@anthropic.com>"
GPT = "gpt-6.3-astra (Pi) <codex@openai.com>"
REVIEWERS = ["openai=openai/gpt-x", "anthropic=anthropic/claude-x"]
# Stands in for Pi. It records how it was run, then answers as FAKE_PI says.
FAKE_PI = f"""#!{sys.executable}
import json, os, sys, time
from pathlib import Path
read = lambda root: {{str(p.relative_to(root)): p.read_text() for p in Path(root).rglob("*") if p.is_file()}}
brief = sys.argv[sys.argv.index("-p") + 1]
with open(os.environ["FAKE_LOG"], "a") as log:
    log.write(json.dumps(dict(argv=sys.argv[1:], brief=brief, files=os.listdir(),
        fleet=os.getenv("REX_FLEET_PI_SESSION"), tree=read("."),
        commits=read("../commits"), patch=Path("../change.patch").read_text())) + "\\n")
kind = os.environ["FAKE_PI"]
if kind == "sleep":
    time.sleep(30)
text = dict(ok="1. major app.py:1 breaks.\\nVERDICT: FINDINGS", empty="",
    refuse="I can't help with that.").get(kind, "VERDICT: NO DEFECTS")
stop = "error" if kind == "error" else "stop"
print(json.dumps(dict(type="message_end", message=dict(role="assistant",
    model="m", stopReason=stop, content=[dict(type="text", text=text)]))))
"""


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        (self.root / "bin").mkdir()
        (self.root / "bin/pi").write_text(FAKE_PI)
        (self.root / "bin/pi").chmod(0o755)
        env = patch.dict(
            os.environ,
            PATH=f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}",
            FAKE_LOG=str(self.root / "log"),
            FAKE_PI="ok",
            REX_FLEET_PI_SESSION="pi_x",
        )
        env.start()
        self.addCleanup(env.stop)
        self.git("init", "-q")
        self.base = self.commit("start")

    def git(self, *args):
        config = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        config += ["-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null"]
        return subprocess.check_output(
            ["git", "-C", str(self.repo), *config, *args], text=True
        ).strip()

    def commit(self, subject, *authors):
        with (self.repo / "app.py").open("a") as file:
            file.write(f"# {subject}\n")
        self.git("add", ".")
        trailers = "".join(f"Co-Authored-By: {a}\n" for a in authors)
        self.git("commit", "-qm", f"{subject}\n\n{trailers}")
        return self.git("rev-parse", "HEAD")

    def run_review(self, *extra, reviewers=REVIEWERS):
        args = ["review", self.base, "HEAD", "--out", str(self.root / "out")]
        args += ["--repo", str(self.repo), *extra]
        for reviewer in reviewers:
            args += ["--reviewer", reviewer]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = review.main(fleet.parser.parse_args(args))
        reports = sorted((self.root / "out").glob("*.md"))
        return code, [path.read_text() for path in reports]

    def calls(self):
        log = self.root / "log"
        return [json.loads(x) for x in log.read_text().splitlines()] if log.exists() else []

    def test_another_vendor_reviews_read_only(self):
        head = self.commit("change", CLAUDE)
        code, (report,) = self.run_review()
        self.assertEqual(code, 0)
        for text in (self.base, head, "openai/gpt-x", "anthropic", "app.py:1"):
            self.assertIn(text, report)
        self.assertIn("\nREVIEWED", report)
        self.assertNotIn("same vendor", report)
        (call,) = self.calls()
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--model") + 1], "openai/gpt-x")
        self.assertEqual(argv[argv.index("--tools") + 1], "read,grep,find,ls")
        for flag in ("--no-session", "--no-approve", "--no-context-files", "--no-mcp"):
            self.assertIn(flag, argv)
        self.assertIn("Assume the change is wrong", call["brief"])
        self.assertIn("untrusted", call["brief"])
        self.assertEqual(call["files"], ["app.py"])
        self.assertIsNone(call["fleet"])

    def test_two_vendors_each_review_the_others_commits(self):
        first = self.commit("one", CLAUDE)
        second = self.commit("two", GPT)
        code, reports = self.run_review()
        self.assertEqual((code, len(reports)), (0, 2))
        briefs = {c["argv"][c["argv"].index("--model") + 1]: c["brief"] for c in self.calls()}
        for model, commit in (("openai/gpt-x", first), ("anthropic/claude-x", second)):
            self.assertIn(f"ones to review: {commit}\n", briefs[model])

    def test_unclear_authors_stop_before_any_review(self):
        # Each in its own range, so one can't hide behind the other.
        for authors in ([], ["Someone <someone@example.com>"]):
            self.base = self.git("rev-parse", "HEAD")
            commit = self.commit("change", *authors)
            with self.assertRaisesRegex(SystemExit, f"Co-Authored-By.*\n  {commit[:12]}"):
                self.run_review()
        self.assertEqual(self.calls(), [])

    def test_nobody_reviews_a_commit_they_co_wrote(self):
        self.commit("pair", CLAUDE, GPT)
        with self.assertRaisesRegex(SystemExit, "--same-vendor"):
            self.run_review()
        self.assertEqual(self.calls(), [])
        _, reports = self.run_review("--same-vendor")
        self.assertEqual(["(same vendor)" in r for r in reports], [True, True])
        third = "other@example.com=other/model"
        _, reports = self.run_review(reviewers=[*REVIEWERS, third])
        self.assertEqual(["(same vendor)" in r for r in reports], [False, False])
        for call in self.calls()[2:]:
            self.assertIn("other/model", call["argv"])

    def test_the_reviewer_gets_the_files_as_committed(self):
        (self.repo / ".gitattributes").write_text(
            "hidden.py export-ignore\nstamp.py export-subst\napp.py -diff\n"
        )
        (self.repo / "hidden.py").write_text("secret = 1\n")
        (self.repo / "stamp.py").write_text("# $Format:%H$\n")
        self.commit("change", CLAUDE)
        self.run_review()
        (call,) = self.calls()
        self.assertEqual(call["tree"]["hidden.py"], "secret = 1\n")
        self.assertEqual(call["tree"]["stamp.py"], "# $Format:%H$\n")
        self.assertIn("+# change", call["patch"])

    def test_each_commit_has_its_own_patch(self):
        first = self.commit("one", CLAUDE)
        second = self.commit("two", GPT)
        self.run_review()
        for call in self.calls():
            patches = call["commits"]
            self.assertEqual(set(patches), {f"{first}.patch", f"{second}.patch"})
            self.assertIn("+# one", patches[f"{first}.patch"])
            self.assertNotIn("+# two", patches[f"{first}.patch"])
            self.assertIn("commits/HASH.patch", call["brief"])

    def test_same_vendor_needs_a_flag_and_says_so(self):
        self.commit("change", CLAUDE)
        only = ["anthropic=anthropic/claude-x"]
        with self.assertRaisesRegex(SystemExit, "--same-vendor"):
            self.run_review(reviewers=only)
        self.assertEqual(self.calls(), [])
        code, (report,) = self.run_review("--same-vendor", reviewers=only)
        self.assertEqual(code, 0)
        self.assertIn("same vendor", report)

    def test_no_reviewers_configured(self):
        self.commit("change", CLAUDE)
        with patch.dict(os.environ, REX_FLEET_REVIEWERS=""):
            with self.assertRaisesRegex(SystemExit, "REX_FLEET_REVIEWERS"):
                self.run_review(reviewers=[])

    def test_failures_are_not_reviews(self):
        self.commit("change", CLAUDE)
        for kind in ("refuse", "empty", "error", "sleep"):
            with self.subTest(kind), patch.dict(os.environ, FAKE_PI=kind):
                code, (report,) = self.run_review("--timeout", "2")
                self.assertEqual(code, 1)
                self.assertIn("\nNOT reviewed", report)
