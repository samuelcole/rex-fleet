# Commands

`python3 fleet.py --help` lists every command, and `fleet.py COMMAND --help` explains
one. `--fleet NAME` goes before the command. You can set `REX_FLEET` instead.

## From any Rex shell

| Command | Effect |
| --- | --- |
| `doctor` | Check this machine's setup. Changes nothing. |
| `fleets` | List the fleets on this machine. |
| `status` | Show session IDs, models, activity and recorded tabs. Inside a session, also its recent mail. |
| `workers` | Print [the workers line](#the-workers-line): who is thinking, computing, blocked or idle. |
| `pi-start MODEL DIRECTORY` | Start a fleet with a Pi coordinator. Needs `--fleet`. |
| `claude-start MODEL DIRECTORY` | Start a fleet with a Claude Code coordinator. Needs `--fleet`. |
| `--prompt-file FILE` | Add to `pi-start` or `claude-start` to give the coordinator its first prompt, so it starts work. |
| `pi-resume`, `claude-resume` | Reopen a stopped coordinator with its history. |
| `start` | Reopen a stopped coordinator and [keep its watchers running](start.md). Needs a `start.json`. |
| `watchers` | Show the coordinator, keeper and watchers. Exits 1 if any is missing. |
| `watchers-stop` | Stop the keeper and watchers. Closes no tab. |

Resume an OpenCode coordinator with `opencode --session SESSION_ID` in Rex. `status`
shows the ID.

## From an agent's session

| Command | Effect |
| --- | --- |
| `register coordinator` | Make the current OpenCode session the coordinator. |
| `spawn TICKET MODEL DIRECTORY [--harness pi\|claude]` | Open a worker's tab. The directory must exist. |
| `assign TICKET 'brief'` | Tell a worker with an open tab to start its ticket. |
| `answer TICKET 'question' 'reply'` | Pass on the person's reply to a question, word for word. Not for merges. |
| `pr-relays OWNER/REPO on` or `off` | Coordinator: opt a tracked repository into merge relays or turn them off (default). |
| `merge-answer TICKET OWNER/REPO#NUMBER SHA ANSWERED_AT 'question' 'reply'` | [Relay one exact merge](#one-merge) to the PR owner. |
| `merge-withdraw OWNER/REPO#NUMBER` | Coordinator: record a stop, even before the first relay. |
| `wait TICKET 'reason' [--computing]` | Coordinator: record why an idle worker waits. Without a reason, clear it. |
| `workers --emoji 🤖 --short app` | Coordinator: change [the workers line](#the-workers-line) for this fleet. |
| `send NAME 'message'` | Send mail to a ticket or to `coordinator`. During a pending [shift](#change-coordinators), the coordinator can also send to `successor`. The coordinator can send to [another fleet's](#message-another-fleet) with `fleet:NAME`. A session can also send to itself, to wake itself from a background script. |
| `send --later NAME 'message'` | Send mail that needs no reply. [Wait for another turn](how-it-works.md#held-mail) for up to five minutes by default. |
| `broadcast 'message' APP-12 APP-13` | Send to several workers with open tabs, in order. Some may get it even if a later one fails. |
| `read` | Read all unread mail, oldest first, and record when it was opened. If there's too much for one go, it says how much is left. |
| `read 7` | Read incoming mail 7 again. |
| `notify 7` | Send the notice for your unread outgoing mail 7 again. |
| `held` | Print the notices for your held mail. Pi's extension runs this when it opens. |
| `save-model` | Save the model this Pi session uses now. Pi's extension runs this after `/model`. |
| `switch TICKET MODEL` | Change an idle Pi or OpenCode worker's model for its next turn. |
| `pre-closed` | Worker: attest that project pre-close and handoff are complete. |
| `close TICKET` | Close a pre-closed idle worker's tab and keep its history. |
| `attach TICKET` | Reopen a closed worker with its history. |
| `shift FILE [MODEL]` | Open a fresh Pi tab for a [shift](#change-coordinators). |
| `shift-check`, `shift-accept` | Preview the handoff, then take over from the new Pi tab. |
| `ack-duplicate ORIGINAL REPLACEMENT` | Record an already-read replacement for a superseded Pi assignment. |
| `shift-cancel`, `shift-undo` | Cancel a pending shift or return to the previous live Pi manager. |
| `handover SESSION_ID` | Give the fleet to another OpenCode session. |

A ticket ID is letters and digits starting with a letter, a hyphen and a number, such
as `APP-12`. Put `--` before the ticket if a message starts with a dash.

Models: `provider/model` for Pi and OpenCode, with an optional `#variant` in OpenCode.
Claude Code takes its own names, such as `sonnet`. Fleet checks Pi and OpenCode models
against the harness's list before it opens a tab.

## Starting with a prompt

```sh
fleet.py --fleet my-project pi-start openai/gpt-5.4-mini ~/code/my-project --prompt-file brief.md
```

This is for scripts, and for agents that start a fleet for you. Use up to 8,000 characters,
and leave out secrets: the text goes on the harness's command line. Fleet can't tell who
wrote the file, so the coordinator is told that it may come from an agent and approves
nothing reserved for a person. To give instructions as yourself, type them in the
coordinator's tab.

If the tab never opened, run the whole command again. If you declined Claude Code's trust
prompt, `claude-resume` doesn't bring the prompt back, so paste it into the tab.

## Several fleets

Without `--fleet`, commands use the fleet called `default`, which only OpenCode can
start. Each named fleet has its own database, mail numbers and tickets, and its tabs
are labelled like `release-6:app-12`. Names are 1–32 lowercase letters, digits or
hyphens, starting with a letter. Give each fleet its own coordinator session.

Include `--fleet` in the commands workers run, because a shared OpenCode service may
not inherit a tab's environment. Fleets share your account and machine, so coordinate
worktrees, claims and builds between them yourself.

### Message another fleet

A coordinator can message another fleet's coordinator on the same machine:

```sh
fleet.py --fleet my-project send fleet:release-6 'The shared build is free again.'
```

The other coordinator sees it from `fleet:my-project`, and replies with
`send fleet:my-project`. Plain mail wakes it, and `--later` waits as usual.

- **Only the current coordinator can send one.** Workers ask their coordinator.
- **It's information or a request, never an order or an approval.** `assign`, `answer`
  and `merge-answer` refuse another fleet, and nothing in it can be started or closed.
  If the person answered something that matters there, they tell that fleet themselves.
- **Keep private project details in their own fleet.** Fleet can't check this.
- **Each coordinator tells the person** what it sent or received in its next message.
- **If the other coordinator isn't running,** the sender is told and the message waits.
  Don't send it again. OpenCode can't say whether a tab is open, so the sender is told
  that instead.
- During a shift it goes to whoever is coordinator at that moment, and unread mail
  moves to the new one when they take over. Fleet checks the sender's role before it
  waits for the other fleet, so a message already on its way still arrives if the
  sender is replaced meanwhile.

The mail is stored in the receiving fleet, so its number belongs to that fleet and the
sender can't use `notify` on it. If that fleet's sessions were opened before this
existed, it still gets the message, with the same limits written in it. Reopen both
coordinators to get the new instructions.

## The workers line

`workers` prints a short list for the end of each message to the person:

```markdown
**🦎 Workers** (6:45 PM)
- **Thinking 1:** app-12
- **Computing 2:** app-13, app-16 (ctest)
- **Blocked 2:**
  - **You:** app-14 (the sidebar)
  - **app-13:** app-15
- **Idle 1:** app-17 (ready to close)
```

| Group | Meaning |
| --- | --- |
| Thinking | The model is working, or mail is on its way to it. |
| Computing | A command is running, even if the worker's turn has ended, or you recorded `--computing`. |
| Blocked | It waits for the reason you recorded, or for an answer to a prompt in its tab. |
| Idle | Its turn ended, with no current reason. Record one, give it work or close it. |
| Unknown | Fleet can't read it, or its tab is open with no session answering. Shown only if there are any. |

Workers whose tab has closed are left out. The command changes no worker, and works from
any shell.

Fleet can't know why a worker waits, so the coordinator records it with `wait`. Start
the reason with `You` if it waits for the person. Text after a colon and a space becomes
a detail, so `You: the sidebar` is listed under **You**. A reason shows only while the
worker's turn is over. It lapses when the worker gets more work, including any mail sent
to it since (`--later` mail counts once it's due or read), or is reopened. So mail the
worker first, and record the reason once its turn is over. Clear a `--computing` reason
when its job ends.

`workers --emoji 🤖` changes the emoji for this fleet. `workers --short app` shows
`app-12` as `12`; `--short ''` turns that off.

Limits:

- **Background jobs:** Fleet finds commands that a worker's shell left running. One that
  serves a port or detached itself might be a leftover server, so the worker stays Idle
  with the process named. macOS hides the details of its own programs, so Fleet misses a
  job made only of those, such as a `/bin/bash` script that only runs `sleep`. Record
  these with `--computing`.
- **Leftovers shown as Computing:** Fleet looks only for TCP ports, so a server that
  listens only on a Unix socket looks like a job. So can a helper, such as an MCP
  server, left behind when its harness was killed. Check the named process.
- **Subagents:** a worker waiting for its own subagent shows as Computing.
- **Pi prompts:** Fleet can't see a dialog in a Pi tab, so that worker shows as busy.
- **OpenCode:** background jobs aren't checked.

## Delegating a ticket

### Worker harnesses

Pi and Claude Code coordinators can choose either local harness. Install and configure both first. Use `spawn app-1 opus /path/to/worktree --harness claude` for interactive Claude Code, or `spawn app-2 provider/model /another/worktree --harness pi` for Pi. Commands are arguments to `fleet.py --fleet NAME`. The worker receives mail and replies through its own harness. Never type into its tab.

By default a worker uses the coordinator's harness, with one exception: a Pi coordinator's `claude-code/MODEL` now launches native Claude Code with `--model MODEL`. Use `--harness pi` to keep that provider in Pi. An unavailable harness is an error, not a fallback. Attach resumes the original session; no history is moved. Changing a Pi model doesn't change harness. OpenCode stays separate. Independent `review` still uses Pi.

Give each coding worker an existing Git worktree of its own. After `spawn`, use
`assign` for the brief and `send` for everything else. Every mail starts a model turn,
so use `send --later` for progress and results that need no reply, and plain `send` for
blockers and questions:

```sh
fleet.py --fleet my-project assign APP-12 'Claim APP-12, reproduce the bug and prepare a fix for review.'
```

An assignment lets the worker start that ticket. It approves no merge, or anything else
the project reserves for a person. The brief is still written by an agent, so it's
marked `human_authority: false`. Fleet checks at `assign` and again at `read` that it
comes from the current coordinator. Only a worker's newest assignment can be read.

## Passing on an answer

Workers send the coordinator their questions for the person. The coordinator asks
[all open questions together](../MANAGER.md#asking-the-person), each with a
recommendation, then passes on each relevant reply separately:

```sh
fleet.py --fleet my-project answer APP-12 'Is "Still opening…" OK for a task that is loading?' 'yes'
```

Quote both word for word, but only the part that answers the question. Leave out
anything private. The worker sees it as `relayed_answer`. It settles that one question,
so the person doesn't have to repeat it in the worker's tab. It never approves a PR,
merge, release, payment or credential. Only the current coordinator can send one, to a
worker with an open tab.

Fleet can't check what the person said. `human_authority` stays `false`, and the worker
relies on the coordinator's quote.

## One merge

**Off by default.** Only enable this if the project's written rules explicitly
allow merge relays. Use the project's durable approval record where it has one;
a relay never replaces it. After `pr-track`, the coordinator can opt in for
this fleet with `pr-relays example/app on`. Set `pr-own` to the author, its
replacement if gone, or [the integrating worker for a batch](../MANAGER.md#compose-changes-before-expensive-checks).

Ask with each PR reference or GitHub URL followed by `at` and a unique SHA
prefix (at least seven hex digits). After the person answers in that session,
only the current coordinator can relay the exact question and reply. Supply the
full lowercase head and the original reply's UTC timestamp, not the relay time:

```sh
fleet.py --fleet my-project merge-answer APP-12 example/app#17 \
  0123456789abcdef0123456789abcdef01234567 2026-01-04T18:20:30Z \
  '2. Merge example/app#17 at 0123456 and example/app#18 at abcdef0?' '1 yes 2: yes'
```

Repeat for #18 with its full head and the same quotes and time. Never cut a
condition. If the exchange can't be shared intact, ask again. Don't guess a
missing time. Fleet checks the adjacent PR and SHA, owner and open, non-draft
GitHub head at send time. **It doesn't interpret the reply.** Both sessions
must stop and ask unless the person clearly approved this merge.

Wait for a separate landing turn from the coordinator. That instruction alone
approves nothing. Before the first merge check **every** relay; immediately
before each merge run `read MAIL_ID` again. Require `merge_relay` for the
right PR and full SHA. This rechecks local ownership and cancellation, not
GitHub. Verify target branch, current open non-draft head, tested base, CI and
project gates. **Direct merges only. Never use `--auto`.** Check the PR's
merge box for auto-merge or a queue entry, and the actual base branch's
protection and active rulesets for a required merge queue. If any apply or
you can't verify them, stop and ask. Even without `--auto`, `gh pr merge`
can enable auto-merge or enqueue the PR on a queue-required branch. Never
bypass the queue. For an immediate merge use the project's method with
`gh pr merge 17 --repo example/app --match-head-commit FULL_SHA`. Fleet never
merges.

On failure stop the batch and check what actually landed. Report to the
coordinator. Retry only after reconciling state and repeating all checks in a
new landing turn. A changed PR head needs fresh approval unless the project's
written rules carry it forward. In that case follow the project's own process:
a Fleet relay still covers only the exact head shown. Follow project rules when
the base moves; never assume a new combination passed.

If the person says wait, run `merge-withdraw example/app#17` and alert the
owner at once, even if you haven't relayed anything yet. This records a stop
for that PR in this fleet, even before tracking or opt-in. It enables neither
and doesn't check GitHub, so verify the reference. Only a reply dated strictly
after the last stop (UTC, to the second) can be relayed. Withdrawal can't stop
a merge already in flight.

A newer relay replaces the old one. `pr-own`, `pr-release`, `pr-relays ... off`
and a coordinator change cancel relays. A canceled quote requires a reply dated
after cancellation.

**Local sender labels aren't authentication.** The worker trusts the coordinator's
quote and timestamp; Fleet can't prove either. Ordinary mail, `answer`, handoffs
and notices never authorize a merge. No merge relay approves a review, release,
production change, payment or credential. Stricter project rules win.

## Pull request ownership

From the coordinator, list the GitHub repositories this fleet covers. Use a
recent `gh` authenticated for github.com with read access to each repository.
The list is fleet-local and additive. No repository is inferred from the
working directory. Fleets without GitHub need not use these commands.

```sh
python3 fleet.py --fleet demo pr-track example/app example/library
python3 fleet.py --fleet demo pr-check
python3 fleet.py --fleet demo pr-own app-1 example/app#17 example/library#3
python3 fleet.py --fleet demo pr-check
python3 fleet.py --fleet demo pr-watch
```

`pr-check` reads every page of open PRs, including drafts. It exits nonzero
for missing owners, detached or unresponsive sessions, or an incomplete GitHub
read. For a full page or multiple pages it reads again in reverse order and
requires the same PRs and draft states. This can catch PRs skipped as pages
shift, but GitHub doesn't provide an atomic snapshot. Retry after changes.
Idle is fine. An empty database is not a clean check. `pr-own` verifies every
PR in the batch is open before recording or transferring responsibility locally.
Follow it with `pr-check`. It doesn't send a brief or grant approval.
If another tracking, assignment or release command finishes during GitHub
verification, retry the interrupted assignment, release, coverage check or
worker close. The watch reports the change instead of a stale inventory.

Only Pi and Claude Code sessions can own PRs. This includes `coordinator` for
work the manager owns directly. That role follows handover; worker links pin
the session ID. Fleet can't tell which session an OpenCode tab is showing:
an unarchived session can outlive a tab switch. OpenCode coordinators and
workers therefore cannot satisfy coverage. In an OpenCode-only fleet, don't
enable tracking expecting to close workers while PRs are open.

`pr-watch` is a foreground loop, not a service. It checks immediately and then
five minutes after each pass. It mails the coordinator when the set of gaps
changes, not on every poll. Stop with Ctrl-C. Restart after a shift or restart
of the machine, or let [`start`](start.md) do that. Polling cannot prevent someone closing a tab outside Fleet or
opening a PR on GitHub. Check again before signing off. GitHub errors mean
unknown coverage, not that any PR has closed.

Fleet's `close` requires a successful fresh check if repositories are tracked.
An open PR blocks pre-close for every worker linked to it, even after a
transfer with `pr-own`. If the person parks or abandons the work, close the PR under the
project's rules; the remote branch can stay. After closure or merge, run
`python3 fleet.py --fleet demo pr-release example/app#17` to confirm the
closed state and remove the link. These commands never write to GitHub.

## Closing finished workers

Never close a worker without completed pre-close. Before cleanup and again
before declaring it safe, the worker checks all its PRs on GitHub. Drafts and
approved PRs count. If any are open or unverifiable, stop. Follow the project's
pre-close procedure, including any required permission. Without a project skill,
complete the handoff checks below. Read outstanding mail and send the final
report **before** running `python3 fleet.py --fleet demo pre-closed` as the worker.
This records completion; it does not perform cleanup, grant approval or close a tab.

Run `pre-closed` in the worker's current Rex tab. Pi and Claude Code check
`REX_BLOCK` against the registered tab. OpenCode's shared service may inherit
another tab's environment: use `pre-closed --block ID` with the current worker
tab ID confirmed by the coordinator. The record is tied to the session and tab. New Fleet mail to or from the worker,
a model switch or a new PR assignment clears it. Work started outside Fleet
is not detectable: always check for later activity. The coordinator verifies
`Pre-closed:` in `status`, the handoff, the saved work and evidence, that claims are released and that jobs have
stopped. Then they confirm that the session is idle, look at the pane for questions or
permission dialogs, and match the ticket's label and block ID before running
`close TICKET`. If anything is unclear, the tab stays open. Never close personal
or coordinator tabs.

Reading mail never closes a tab. A message saying "done", or an idle status, doesn't
prove the work is finished.

Use Fleet to close and reopen workers. Closing tabs by hand, or switching conversations
inside one, leaves Fleet's records out of date. A closed OpenCode session can still
receive mail and run.

## Review

```sh
export REX_FLEET_REVIEWERS='anthropic=PROVIDER/MODEL'  # one is enough
fleet.py review origin/main HEAD
```

`review` reads who wrote `BASE..HEAD` from the `Co-Authored-By` trailers and asks a
fresh session to look for defects. One vendor is enough. If you name reviewers from
several, it picks one that didn't write the change, which may catch more. Name each reviewer as `VENDOR=provider/model`, using
models from `pi --list-models`, in `REX_FLEET_REVIEWERS` or with `--reviewer`.
`anthropic` and `openai` stand for `noreply@anthropic.com` and `codex@openai.com`. For
another vendor, use its trailer address as the vendor name.

- If two vendors wrote the change, each one's commits are reviewed by the other, if
  you have named both.
- A missing or unknown trailer on any commit, including a person's, stops it before
  anything runs. Merge commits are skipped, though their changes are still in the diff.
- If every reviewer you named helped write the commits, one of them reviews them in a
  fresh session, and the report says "same vendor".
- The reviewer gets the files as committed, whatever `.gitattributes` says, with the
  combined diff and each commit's patch. Submodules are left out, and a symlink is a
  file holding its target.
- Each review is a fresh Pi session with only `read`, `grep`, `find` and `ls`, limited to
  20 minutes (`--timeout` seconds). Other harnesses can't run reviews yet. Read-only isn't
  a sandbox: it can read any file you can, and the change goes to that model's provider.

Reports go to `~/.local/share/rex-fleet/reviews` (`--out`), one per author vendor, with
the base, head, authors, reviewer, exit state and findings. A timeout, error, empty
answer or answer without a verdict, such as a refusal, is **NOT reviewed**, and the
command exits 1. Findings don't change the exit code. A report approves nothing and
blocks nothing, and a new head makes it out of date.

## Change coordinators

For a new terminal, resume the same coordinator. Claude Code only supports resume.

### Pi shift

At a quiet moment, ask your manager to prepare a shift. Keep both tabs open.
The outgoing manager writes a private UTF-8 JSON file (8 KiB maximum). Use these
exact keys with nonempty strings; use `none` where there's nothing to report:

```json
{
  "priorities": "Finish the import fix",
  "questions": "none",
  "approvals": "none",
  "jobs": "CI on PR 12; check with gh pr checks 12",
  "workers": "APP-12 waiting on CI",
  "next": "Verify the PR head and review the test log",
  "decisions": "See docs/decisions.md"
}
```

In `questions`, save the [full list of open questions](../MANAGER.md#asking-the-person)
with current numbers and the next unused number. Note deferrals separately. A shift
isn't an answer: continue the same list.

Link lasting decisions and original evidence for any unused
approval, including the person's words and exact commit. Verify it independently or
ask again. **Neither the handoff nor mail grants authority.** Leave out secrets.

1. The manager runs `shift FILE [MODEL]`. The new `FLEET:coordinator@…` tab uses
   the same project directory and, by default, the current Pi model. It gets no
   conversation history or worker control. Check for prompts. The original manager
   can run `shift-cancel` before acceptance; this doesn't close a tab. Until then
   the two can mail each other with `send successor` and `send coordinator`.
2. In the new tab ask: “Run `shift-check`, read the project rules, compare `status`,
   unread mail, PR heads and jobs with the handoff, and list discrepancies. Wait for
   my confirmation.” The check shows a snapshot of the file and the first 500
   characters of each unread message without opening it. Repeat `shift-check` if it
   reports more mail. Resolve differences first.
3. Tell the new manager directly to run `shift-accept`, then `status` and `read`.
   Fleet checks that `shift-check` ran, not what the agent verified or who confirmed.
   Wait for the other tab to be idle and for workers to read assignments and answers.
   Check the coordinator ID and live model in `status`, not the original tab label.
4. To go back, have the current manager run `shift-undo` while the previous tab is
   still live and idle. Check `status` and `read` there. Undo moves ownership and
   unread mail back, not work done or messages already read. If the current manager
   stops, use `pi-resume` first.

#### If a superseded assignment blocks a shift

A worker can't read an old assignment once a newer one replaces it. If a legacy
inbox contains two copies, first confirm the mail numbers. In the **current Pi
coordinator**, run `ack-duplicate 12 19` only if 12 is the unopened copy and 19
is the latest assignment that worker has already read. Fleet checks both are
assignments from this coordinator to the same worker with byte-identical bodies.
This works even if the worker's tab is closed.

Fleet records the two IDs, coordinator and time separately. It doesn't mark mail
opened, repeat the assignment or start a shift. Only that original ID stops
blocking acceptance and undo. Other unread assignments and answers still block.
If the numbers or instructions don't match, stop and investigate. Don't edit the
database or resend a brief to clear the check.

### OpenCode

If you only need a new terminal, resume the same session. For a fresh conversation,
start a separate top-level OpenCode session in Rex. Confirm its `OPENCODE_SESSION_ID`
with the person running it. Don't register it as a worker, or accept a target ID only
from agent mail.

1. Save a private handoff with the full list of open questions, current numbers,
   next unused number, deferrals, worktrees and ticket status. Continue that list
   in the new session. It doesn't inherit the chat history, inbox or permissions.
2. In the **current coordinator**, run `handover SESSION_ID` with the new session's full
   ID. If it reports unread mail, read that and update the handoff first.
3. In the new session, run `status`. Check the coordinator ID and ticket list before
   you retire the old session. Look at each new tab once for questions or prompts.

Handover moves the coordinator role and every ticket in one transaction, including
closed ones. It doesn't move Rex tabs. New mail to `coordinator` goes to the new
session. Existing mail keeps its sender and recipient, and workers can still read what
the former coordinator sent, except unread assignments and answers. Only the current
coordinator can hand over again. If its tab closed, resume that session first.
