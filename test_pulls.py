# SPDX-License-Identifier: Apache-2.0
import json
import sqlite3
import subprocess
import unittest
from unittest.mock import patch

import fleet
import pulls


class PullTests(unittest.TestCase):
    def setUp(self):
        db = sqlite3.connect(":memory:")
        db.row_factory = sqlite3.Row
        db.executescript(fleet.schema)
        db.executemany(
            "INSERT INTO workers VALUES(?,?,?,?)",
            [
                ("coordinator", "pi_manager", None, "m"),
                ("app-1", "pi_one", "pi_manager", "a"),
                ("app-2", "claude_two", "pi_manager", "b"),
                ("app-3", "ses_three", "pi_manager", "c"),
            ],
        )
        db.commit()
        self.addCleanup(db.close)
        self.addCleanup(patch.stopall)
        patch.dict(fleet.os.environ, REX_BLOCK="a").start()
        patch.object(fleet, "db", db, create=True).start()
        patch.object(fleet, "me", "pi_manager", create=True).start()
        self.pi = patch.object(fleet, "pi_call", return_value={"idle": True}).start()
        self.gh = patch.object(
            pulls,
            "github",
            return_value=[
                '[{"number":1,"draft":true}]',
                '[{"number":2,"draft":false}]',
            ],
        ).start()
        self.gh.side_effect = lambda endpoint, query: (
            ["open"] if query == ".state" else self.gh.return_value
        )
        patch("builtins.print").start()
        pulls.track(fleet, ["A/B"])

    sha = "a" * 40
    question = f"2. Merge a/b#2 at {sha}?"

    def prepare_merge(self):
        pulls.own(fleet, "app-1", ["a/b#2"])
        self.gh.return_value = [self.sha]

    def test_merge_only_once_after_read_by_owner(self):
        self.prepare_merge()
        fleet.merge_answer("app-1", "a/b#2", self.sha, self.question, "2 Yes")
        self.assertIn("Merge relay #1", str(self.pi.call_args))
        for fleet.me in ("pi_manager", "claude_two", "pi_one"):
            with self.assertRaises(SystemExit):
                fleet.merge_check(1)
        with patch("builtins.print") as output:
            fleet.read(1)
            mail = json.loads(output.call_args.args[0])
            self.assertEqual(
                mail["merge_relay"], {"repo": "a/b", "number": 2, "sha": self.sha}
            )
            self.assertEqual(
                mail["relayed_answer"], {"question": self.question, "answer": "2 Yes"}
            )
            self.assertFalse(mail["human_authority"])
            fleet.merge_check(1)
            self.assertIn(
                f"a/b#2 --match-head-commit {self.sha}", output.call_args.args[0]
            )
        with self.assertRaises(SystemExit):
            fleet.merge_check(1)

    def test_merge_replies_are_quotes_not_parsed_consent(self):
        self.prepare_merge()
        question = f"2. Merge [#2](https://github.com/a/b/pull/2) at `{self.sha[:7]}`?"
        for i, reply in enumerate(
            ("1 yes 2: yes", "merge", "2 a, this is how it already works"), 1
        ):
            fleet.merge_answer("app-1", "a/b#2", self.sha, question, reply)
            with patch.object(fleet, "me", "pi_one"), patch("builtins.print") as output:
                fleet.read(i)
                mail = json.loads(output.call_args.args[0])
                self.assertEqual(
                    mail["relayed_answer"], {"question": question, "answer": reply}
                )
                self.assertIn("not consent", mail["answer_scope"])
        with self.assertRaises(SystemExit):
            fleet.merge_answer("app-1", "a/b#2", self.sha[:7], question, "merge")
        self.gh.return_value = ["b" * 40]
        with self.assertRaises(SystemExit):
            fleet.merge_answer("app-1", "a/b#2", self.sha, question, "merge")

    def test_withdrawal_during_lookup_wins(self):
        self.prepare_merge()
        fleet.merge_answer("app-1", "a/b#2", self.sha, self.question, "merge")
        fleet.me = "pi_one"
        fleet.read(1)

        def withdraw(endpoint, query):
            with patch.object(fleet, "me", "pi_manager"):
                fleet.merge_withdraw("a/b#2")
            return [self.sha]

        self.gh.side_effect = withdraw
        with self.assertRaisesRegex(SystemExit, "no longer current"):
            fleet.merge_check(1)

    def test_invalid_merge_relays(self):
        self.prepare_merge()
        for ticket, question, reply in [
            ("app-2", self.question, "2 yes"),
            ("app-1", self.question.replace("#2", "#1"), "2 yes"),
            ("app-1", self.question.replace(self.sha, "a" * 6), "2 yes"),
            ("app-1", self.question.replace(self.sha, "b" * 40), "2 yes"),
            ("app-1", self.question + " or c/d#3?", "yes"),
            ("app-1", self.question + " and #3?", "yes"),
            ("app-1", self.question + " or bbbbbbb?", "yes"),
            ("app-1", self.question, " "),
        ]:
            with (
                self.subTest(ticket=ticket, question=question, reply=reply),
                self.assertRaises(SystemExit),
            ):
                fleet.merge_answer(ticket, "a/b#2", self.sha, question, reply)
        fleet.me = "claude_two"
        with self.assertRaises(SystemExit):
            fleet.merge_answer("app-1", "a/b#2", self.sha, self.question, "2 yes")
        self.assertFalse(fleet.db.execute("SELECT * FROM messages").fetchall())

    def test_plain_mail_and_ordinary_answers_never_grant_merge(self):
        self.prepare_merge()
        fleet.send("app-1", f"Question: {self.question}\nAnswer: 2 yes")
        fleet.answer("app-1", self.question, "2 yes")
        fleet.me = "pi_one"
        fleet.read()
        for mail in (1, 2):
            with self.assertRaises(SystemExit):
                fleet.merge_check(mail)

    def test_merge_rechecks_after_delivery(self):
        self.prepare_merge()
        for mail, change in enumerate(
            ("withdraw", "transfer", "head", "offline", "shift"), 1
        ):
            fleet.merge_answer("app-1", "a/b#2", self.sha, self.question, "2 yes")
            with patch.object(fleet, "me", "pi_one"):
                fleet.read(mail)
            if change == "withdraw":
                fleet.merge_withdraw("a/b#2")
            elif change == "transfer":
                pulls.own(fleet, "coordinator", ["a/b#2"])
                pulls.own(fleet, "app-1", ["a/b#2"])
            elif change == "head":
                self.gh.return_value = ["b" * 40]
            elif change == "offline":
                self.gh.return_value = []
            else:
                with fleet.db:
                    fleet.db.execute(
                        "UPDATE workers SET sid='pi_new' WHERE name='coordinator'"
                    )
            with patch.object(fleet, "me", "pi_one"):
                with self.assertRaises(SystemExit):
                    fleet.merge_check(mail)
                self.gh.return_value = [self.sha]
                if change == "offline":
                    fleet.merge_check(mail)
                with self.assertRaises(SystemExit):
                    fleet.merge_check(mail)

    def test_draft_and_regular_across_pages(self):
        self.assertEqual(
            pulls.inspect(fleet)[1], ["a/b#1 (draft): no owner", "a/b#2: no owner"]
        )
        pulls.own(fleet, "app-1", ["a/B#1", "a/b#2"])
        with self.assertRaisesRegex(SystemExit, "pr-release"):
            fleet.manage("close", "app-1")
        self.pi.return_value = {"idle": False}
        pulls.check(fleet)
        self.pi.side_effect = ConnectionRefusedError()
        self.assertEqual(len(pulls.inspect(fleet)[1]), 2)
        with self.assertRaises(SystemExit):
            pulls.check(fleet)

    def test_transfer_shift_and_reopen(self):
        pulls.own(fleet, "app-1", ["a/b#1"])
        pulls.own(fleet, "coordinator", ["a/b#1", "a/b#2"])
        with (
            patch.object(fleet, "me", "pi_one"),
            self.assertRaisesRegex(SystemExit, "pr-release"),
        ):
            fleet.pre_closed()
        with fleet.db:
            fleet.db.execute("UPDATE workers SET sid='pi_new' WHERE name='coordinator'")
        with self.assertRaises(SystemExit):
            pulls.check(fleet)
        fleet.me = "pi_new"
        pulls.check(fleet)
        self.gh.side_effect = None
        self.gh.return_value = ["open"]
        with self.assertRaises(SystemExit):
            pulls.release(fleet, "a/b#1")
        self.gh.return_value = ["closed"]
        pulls.release(fleet, "a/b#1")
        self.gh.return_value = ['[{"number":1,"draft":false}]']
        self.assertEqual(pulls.inspect(fleet)[1], ["a/b#1: no owner"])

    def test_no_silent_detach_or_replacement(self):
        pulls.own(fleet, "app-1", ["a/b#1"])
        with fleet.db:
            fleet.db.execute("UPDATE workers SET block=NULL WHERE name='app-1'")
        with self.assertRaises(SystemExit):
            pulls.own(fleet, "app-1", ["a/b#2"])
        with fleet.db:
            fleet.db.execute(
                "UPDATE workers SET sid='pi_new',block='d' WHERE name='app-1'"
            )
        self.assertIn("not verified", pulls.inspect(fleet)[1][0])
        fleet.me = "pi_new"
        with self.assertRaises(SystemExit):
            pulls.own(fleet, "app-1", ["a/b#1"])
        with self.assertRaises(SystemExit):
            pulls.release(fleet, "a/b#1")

    def test_invalid_batch_rolls_back(self):
        for value in [
            "a/..#1",
            "a/b#0",
            "a/b#-1",
            "--x/y#2",
            "a/b#2\n",
            "a/b?x#1",
            "a/b#1/2",
        ]:
            with self.assertRaises(ValueError):
                pulls.own(fleet, "app-1", ["a/b#1", value])
        with self.assertRaises(SystemExit):
            pulls.own(fleet, "app-1", ["other/b#1"])
        pulls.guard(fleet, "app-1")

    def test_cannot_mistake_errors_for_no_open_prs(self):
        for response in [[], ["{}"], ["[]", "oops"], ['[{"number":1}]']]:
            self.gh.return_value = response
            with self.assertRaises(SystemExit):
                pulls.check(fleet)
        self.gh.side_effect = subprocess.TimeoutExpired("gh", 60)
        with self.assertRaises(SystemExit):
            pulls.check(fleet)

    def test_pre_close_is_worker_only_and_invalidated_by_mail(self):
        self.gh.return_value = ["[]"]
        with self.assertRaises(SystemExit):
            fleet.pre_closed()
        with patch.object(fleet, "me", "pi_one"):
            fleet.pre_closed()
        with patch.object(fleet, "notify"):
            fleet.send("app-1", "Another task")
        with self.assertRaisesRegex(SystemExit, "pre-closed"):
            fleet.manage("close", "app-1")
        with (
            patch.object(fleet, "me", "pi_one"),
            self.assertRaisesRegex(SystemExit, "outstanding mail"),
        ):
            fleet.pre_closed()

    def test_close_checks_fresh_coverage_and_block(self):
        with patch.object(fleet, "me", "pi_one"):
            fleet.pre_closed()
        with self.assertRaisesRegex(SystemExit, "coverage incomplete"):
            fleet.manage("close", "app-1")
        self.gh.return_value = ["[]"]
        with fleet.db:
            fleet.db.execute("UPDATE workers SET block='other' WHERE name='app-1'")
        with self.assertRaisesRegex(SystemExit, "pre-closed"):
            fleet.manage("close", "app-1")

    def test_unknown_or_closed_pr_does_not_pin_worker(self):
        for result in [["closed"], [], subprocess.CalledProcessError(1, ["gh"])]:
            self.gh.side_effect = [["open"], result]
            with self.assertRaisesRegex(SystemExit, "a/b#999"):
                pulls.own(fleet, "app-1", ["a/b#1", "a/b#999"])
            pulls.guard(fleet, "app-1")
            self.assertFalse(fleet.db.execute("SELECT 1 FROM pr_owners").fetchone())

    def test_release_during_assignment_cannot_be_undone(self):
        pulls.own(fleet, "coordinator", ["a/b#1"])

        def fetch(endpoint, query):
            if endpoint.endswith("/2"):
                with patch.object(pulls, "github", return_value=["closed"]):
                    pulls.release(fleet, "a/b#1")
            return ["open"]

        self.gh.side_effect = fetch
        with self.assertRaisesRegex(SystemExit, "retry"):
            pulls.own(fleet, "app-1", ["a/b#1", "a/b#2"])
        pulls.guard(fleet, "app-1")
        self.assertFalse(fleet.db.execute("SELECT 1 FROM pr_owners").fetchone())

    def test_old_tab_cannot_attest_to_replacement_tab(self):
        with fleet.db:
            fleet.db.execute("UPDATE workers SET block='replacement' WHERE name='app-1'")
        with patch.object(fleet, "me", "pi_one"):
            with self.assertRaisesRegex(SystemExit, "current"):
                fleet.pre_closed()
            self.assertIsNone(fleet.db.execute("SELECT 1 FROM preclosed").fetchone())
            with patch.dict(fleet.os.environ, REX_BLOCK="replacement"):
                fleet.pre_closed()

    def test_track_during_check_and_watch_invalidates_inventory(self):
        def fetch(*args):
            pulls.track(fleet, ["a/c"])
            return ["[]"]

        self.gh.side_effect = fetch
        with self.assertRaisesRegex(SystemExit, "coverage incomplete"):
            pulls.check(fleet)
        with (
            patch.object(fleet, "send") as send,
            patch.object(pulls.time, "sleep", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            pulls.watch(fleet)
        self.assertIn("retry", send.call_args.args[1])

    def test_track_during_close_requires_new_check(self):
        with patch.object(fleet, "me", "pi_one"):
            fleet.pre_closed()

        def fetch(*args):
            pulls.track(fleet, ["a/c"])
            return ["[]"]

        self.gh.side_effect = fetch
        with patch.object(fleet, "cmd", return_value={"child": None}):
            with self.assertRaisesRegex(SystemExit, "retry"):
                fleet.manage("close", "app-1")
        self.pi.assert_not_called()

    def test_page_shift_cannot_hide_oldest_pr(self):
        items = [{"number": n, "draft": False} for n in range(101, 0, -1)]
        pulls.own(fleet, "coordinator", [f"a/b#{n}" for n in range(2, 102)])
        self.gh.side_effect = [[json.dumps(items[:100]), "[]"], [json.dumps(items[1:])]]
        with self.assertRaisesRegex(SystemExit, "coverage incomplete"):
            pulls.check(fleet)

    def test_opencode_coordinator_without_block_gets_explicit_limit(self):
        with fleet.db:
            fleet.db.execute(
                "UPDATE workers SET sid='ses_mgr',block=NULL WHERE name='coordinator'"
            )
        fleet.me = "ses_mgr"
        with self.assertRaisesRegex(SystemExit, "OpenCode"):
            pulls.own(fleet, "coordinator", ["a/b#1"])

    def test_other_clients(self):
        with patch.object(fleet, "cmd") as cmd, patch.object(fleet, "api") as api:
            cmd.side_effect = [
                {"child": {"pid": 42}},
                [{"sessionId": "two", "pid": 42}],
                {"child": {"name": "opencode", "pid": 4}},
            ]
            api.return_value = {"id": "ses_three"}
            pulls.own(fleet, "app-2", ["a/b#1"])
            # A tab can switch sessions without archiving the original one.
            with self.assertRaisesRegex(SystemExit, "OpenCode"):
                pulls.own(fleet, "app-3", ["a/b#2"])
            self.assertFalse(pulls.live(fleet, fleet.worker("app-3")))
            cmd.side_effect = [
                {"child": {"pid": 40}},
                [{"sessionId": "two", "pid": 42}],
                {"child": None},
            ]
            self.assertEqual(len(pulls.inspect(fleet)[1]), 2)

    def test_watch_deduplicates_and_rearms(self):
        with (
            patch.object(fleet, "send") as send,
            patch.object(
                pulls.time, "sleep", side_effect=[None, None, None, KeyboardInterrupt]
            ),
        ):
            self.gh.side_effect = [['[{"number":1,"draft":true}]']] * 2 + [
                ["[]"],
                ['[{"number":1,"draft":true}]'],
            ]
            with self.assertRaises(KeyboardInterrupt):
                pulls.watch(fleet)
            self.assertEqual(send.call_count, 2)
