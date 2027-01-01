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
        fleet.pr_relays("a/b", "on")

    def relay(
        self, question=question, reply="yes", *, ticket="app-1", sha=sha, second=1
    ):
        fleet.merge_answer(
            ticket, "a/b#2", sha, f"2020-01-01T00:00:{second:02}Z", question, reply
        )

    def owner_read(self, mail=1):
        with patch.object(fleet, "me", "pi_one"), patch("builtins.print") as output:
            fleet.read(mail)
            return json.loads(output.call_args.args[0])

    def test_merge_opt_in_is_per_repository_and_off_by_default(self):
        pulls.own(fleet, "app-1", ["a/b#2"])
        self.gh.return_value = [self.sha]
        pulls.track(fleet, ["a/c"])
        fleet.pr_relays("a/c", "on")
        with self.assertRaisesRegex(SystemExit, "off"):
            self.relay()
        with patch.object(fleet, "me", "pi_one"), self.assertRaises(SystemExit):
            fleet.pr_relays("a/b", "on")
        fleet.pr_relays("a/b", "on")
        self.relay()
        self.assertIn("Merge relay #1", str(self.pi.call_args))
        self.assertEqual(self.owner_read(), self.owner_read())
        mail = self.owner_read()
        self.assertEqual(mail["merge_relay"]["answered_at"], "2020-01-01 00:00:01")
        self.assertEqual(mail["merge_relay"]["sha"], self.sha)
        self.assertIn("production change", mail["answer_scope"])
        self.assertIn("never --auto", mail["answer_scope"])
        self.assertIn("merge queue", mail["answer_scope"])
        self.assertFalse(mail["human_authority"])
        fleet.pr_relays("a/b", "off")
        fleet.pr_relays("a/b", "on")
        self.assertNotIn("merge_relay", self.owner_read())

    def test_merge_question_binds_only_adjacent_head(self):
        self.prepare_merge()
        for i, question in enumerate(
            (
                "Merge a/b#2 at aaaaaaa and a/b#3 at bbbbbbb?",
                "Merge a/b#2 at aaaaaaa (fixes #7)?",
                "Merge a/b#2 at aaaaaaa, tested 20270101?",
                "Merge a/b#2 at aaaaaaa, CI run 53179490365?",
                "Merge a/b#2 at aaaaaaa onto main bbbbbbb?",
            ),
            1,
        ):
            self.relay(question, second=i)
            self.assertEqual(self.owner_read(i)["relayed_answer"]["question"], question)

    def test_merge_replies_are_quotes_not_parsed_consent(self):
        self.prepare_merge()
        question = f"2. Merge [#2](https://github.com/a/b/pull/2) at `{self.sha[:7]}`?"
        for i, reply in enumerate(
            ("1 yes 2: yes", "merge", "2 a, this is how it already works"), 1
        ):
            self.relay(question, reply, second=i)
            with patch.object(fleet, "me", "pi_one"), patch("builtins.print") as output:
                fleet.read(i)
                mail = json.loads(output.call_args.args[0])
                self.assertEqual(
                    mail["relayed_answer"], {"question": question, "answer": reply}
                )
                self.assertIn("not consent", mail["answer_scope"])
        with self.assertRaises(SystemExit):
            self.relay(question, sha=self.sha[:7])
        self.gh.return_value = ["b" * 40]
        with self.assertRaises(SystemExit):
            self.relay(question, second=4)

    def test_wait_before_first_relay_requires_a_newer_answer(self):
        self.prepare_merge()
        fleet.db.create_function("current_timestamp", 0, lambda: "2020-01-01 00:00:02")
        fleet.merge_withdraw("A/B#2")
        fleet.db.create_function("current_timestamp", 0, lambda: "2020-01-01 00:00:04")
        fleet.merge_withdraw("a/b#2")
        for second in (1, 2, 3, 4):
            with self.assertRaisesRegex(SystemExit, "newer answer"):
                self.relay(second=second)
        self.relay(second=5)
        self.assertEqual(self.owner_read()["merge_relay"]["sha"], self.sha)

    def test_wait_leaves_another_pr_in_the_same_batch_alone(self):
        self.prepare_merge()
        pulls.own(fleet, "app-1", ["a/b#3"])
        fleet.merge_withdraw("a/b#2")
        self.gh.return_value = ["b" * 40]
        fleet.merge_answer(
            "app-1",
            "a/b#3",
            "b" * 40,
            "2020-01-01T00:00:01Z",
            "Merge a/b#2 at aaaaaaa and a/b#3 at bbbbbbb?",
            "yes",
        )
        self.assertEqual(self.owner_read()["merge_relay"]["number"], 3)

    def test_wait_does_not_require_or_enable_tracking_or_relays(self):
        with patch.object(fleet, "me", "pi_one"), self.assertRaises(SystemExit):
            fleet.merge_withdraw("a/b#2")
        fleet.merge_withdraw("a/c#2")
        self.assertNotIn("a/c", pulls.tracked(fleet))
        fleet.merge_withdraw("a/b#2")
        self.assertFalse(fleet.db.execute("SELECT * FROM merge_repos").fetchall())
        self.prepare_merge()
        with self.assertRaisesRegex(SystemExit, "newer answer"):
            self.relay()

    def test_withdrawal_during_lookup_wins(self):
        self.prepare_merge()
        fleet.db.create_function("current_timestamp", 0, lambda: "2020-01-01 00:00:02")
        self.relay()

        def withdraw(endpoint, query):
            with patch.object(fleet, "me", "pi_manager"):
                fleet.merge_withdraw("a/b#2")
            return [self.sha]

        self.gh.side_effect = withdraw
        with self.assertRaisesRegex(SystemExit, "newer answer"):
            self.relay(second=2)
        self.assertIn("Withdrawn", self.owner_read()["answer_scope"])
        self.assertNotIn("merge_relay", self.owner_read())
        self.gh.side_effect = None
        with self.assertRaisesRegex(SystemExit, "newer answer"):
            self.relay()
        self.relay(second=3)
        self.assertIn("merge_relay", self.owner_read(2))

    def test_merge_needs_verified_open_head_and_original_reply_time(self):
        self.prepare_merge()
        for heads in ([], ["inactive"], [self.sha, self.sha]):
            self.gh.return_value = heads
            with self.assertRaises(SystemExit):
                self.relay()
        self.gh.return_value = [self.sha]
        with self.assertRaisesRegex(SystemExit, "future"):
            fleet.merge_answer(
                "app-1", "a/b#2", self.sha, "9999-01-01T00:00:00Z", self.question, "yes"
            )
        self.relay()
        with fleet.db:
            fleet.db.execute("UPDATE pr_owners SET sid='pi_other'")
        with self.assertRaisesRegex(SystemExit, "pr-own"):
            self.owner_read()

    def test_invalid_merge_relays(self):
        self.prepare_merge()
        for ticket, question, reply in [
            ("app-2", self.question, "2 yes"),
            ("app-1", self.question.replace("#2", "#1"), "2 yes"),
            ("app-1", self.question.replace(self.sha, "a" * 6), "2 yes"),
            ("app-1", self.question.replace(self.sha, "b" * 40), "2 yes"),
            ("app-1", "3. **Merge:** #2? I recommend yes.", "yes"),
            ("app-1", "Merge a/b#2 at bbbbbbb and a/b#3 at aaaaaaa?", "yes"),
            ("app-1", "Merge a/b#2 and a/b#3 at aaaaaaa?", "yes"),
            ("app-1", self.question, " "),
        ]:
            with (
                self.subTest(ticket=ticket, question=question, reply=reply),
                self.assertRaises(SystemExit),
            ):
                self.relay(question, reply, ticket=ticket)
        fleet.me = "claude_two"
        with self.assertRaises(SystemExit):
            self.relay()
        self.assertFalse(fleet.db.execute("SELECT * FROM messages").fetchall())

    def test_plain_mail_and_ordinary_answers_never_grant_merge(self):
        self.prepare_merge()
        fleet.send("app-1", f"Question: {self.question}\nAnswer: 2 yes")
        fleet.answer("app-1", self.question, "2 yes")
        for mail in (1, 2):
            self.assertNotIn("merge_relay", self.owner_read(mail))

    def test_transfer_cancels_even_if_owner_returns(self):
        self.prepare_merge()
        self.relay()
        pulls.own(fleet, "coordinator", ["a/b#2"])
        pulls.own(fleet, "app-1", ["a/b#2"])
        self.assertNotIn("merge_relay", self.owner_read())

    def test_release_cancels_relay(self):
        self.prepare_merge()
        self.relay()
        self.gh.side_effect = None
        self.gh.return_value = ["closed"]
        pulls.release(fleet, "a/b#2")
        self.assertIsNotNone(
            fleet.db.execute("SELECT canceled FROM merge_quotes").fetchone()[0]
        )
        self.assertNotIn("merge_relay", self.owner_read())

    def test_handover_cancels_even_if_manager_returns(self):
        with fleet.db:
            fleet.db.execute(
                "UPDATE workers SET sid='ses_old' WHERE name='coordinator'"
            )
            fleet.db.execute(
                "UPDATE workers SET manager='ses_old' WHERE manager='pi_manager'"
            )
        fleet.me = "ses_old"
        self.prepare_merge()
        self.relay()
        with patch.object(fleet, "api", side_effect=lambda path: {"id": path[1:]}):
            fleet.handover("ses_new")
            fleet.me = "ses_new"
            fleet.handover("ses_old")
        self.assertNotIn("merge_relay", self.owner_read())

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
