# Rex Fleet

Run one session per ticket, each in its own Rex tab. Choose OpenCode,
native Claude Code or Pi for each fleet. A manager session
can assign work, switch a worker's model, and receive replies. You can open
any tab to read the conversation or take over.

```text
Rex
├── coordinator    Plan work and collect results
├── app-12         Implement a change with Claude
└── app-13         Review a change with GPT
```

Workers are independent top-level sessions. Each can use its own subagents.
Rex handles the tabs. The selected harness handles conversations and model selection.
Fleet never types messages into a terminal.

**Managing a fleet?** Read the [manager checklist](MANAGER.md) on startup
and handover. It covers assignments, permissions, shared resources, checking
results and closing finished tabs.

## Try it

Early prototype. The original workflow was tested on macOS with Python 3,
[OpenCode](https://opencode.ai/) 2.6.7 and [Rex](https://www.superlogical.com/rex/docs)
1.0.1. Use Python 3.10+ with SQLite. No Python packages or background daemon
are required by Fleet. Model calls use your configured providers and may cost money.

```sh
git clone https://github.com/samuelcole/rex-fleet.git
cd rex-fleet
python3 fleet.py --help
```

Start OpenCode in a Rex tab. **Ask that OpenCode session to run the following
commands with its shell tool.** The tool supplies `OPENCODE_SESSION_ID`;
the manager also needs `REX_BLOCK`. Use the absolute path to `fleet.py` when
working outside this checkout. Pick model IDs available in `/models`.

```sh
python3 fleet.py register coordinator
python3 fleet.py spawn APP-12 claude-agent/sonnet "$PWD"
python3 fleet.py spawn APP-13 openai/gpt-6.3-astra "$PWD"
python3 fleet.py send APP-12 'Send APP-13 a ping. Ask for one reply, then report the result to coordinator. No edits.'
python3 fleet.py status
```

The example shares a directory for a messaging test. For coding, give each
worker an existing, separate Git worktree and a clear scope. Fleet doesn't
claim issues, create worktrees or grant permissions. A ticket ID consists of a
letter-led alphanumeric project key, a hyphen and a positive integer.

## Separate fleets

Omitting `--fleet` keeps the original `default` fleet and database. To use
another fleet, put `--fleet release-6` before the command, or set `REX_FLEET`.
Run `python3 fleet.py fleets` to list local names. Use a separate manager
session for each fleet. For example, from a fresh OpenCode session:

```sh
python3 fleet.py --fleet release-6 register coordinator
python3 fleet.py --fleet release-6 spawn APP-12 openai/gpt-6.3-astra "$PWD"
python3 fleet.py --fleet release-6 status
```

Named fleets have separate SQLite files, mail numbers, ownership and ticket
names. Tabs use labels like `release-6:app-12`. Use the explicit fleet flag in
worker commands too; a shared OpenCode service may not inherit a tab's
environment. Fleet names use 1–32 lowercase letters, digits or hyphens,
starting with a letter. Fleets share the OS account and machine resources.
Coordinate worktrees, issue claims and builds across fleets yourself.

## Try a native Claude Code fleet (experimental)

With Claude Code already on PATH, run this in a Rex shell:

```sh
python3 /path/to/fleet.py --fleet trial-claude claude-start opus "$PWD"
```

The new tab runs Claude Code directly. Its `spawn APP-12 sonnet DIRECTORY`
opens another native Claude Code tab. Use `latest` in the manager session
and `assign APP-12 MESSAGE_ID BRIEF` to delegate. Fleet uses session-scoped
`--settings` hooks, leaving global settings alone. `UserPromptSubmit` stores
the transcript path and a digest of the manager's prompt locally. Fleet reads
the latest matching user turn from the transcript when checking an assignment.
If the transcript hasn't caught up, retry after the turn is recorded. Use
plain text requests; attachments and tool outputs are excluded.

This requires Claude Code with `claude agents --json` and `asyncRewake`
hooks enabled. A background hook waits on a local socket for up to 24 hours
from session start or the last completed turn. It sends mail numbers as a
system reminder. If hooks are disabled or the listener expires, check `status`
and `read` manually. A queued notice doesn't prove the agent saw it.
Use `/model` in the Claude Code tab. Fleet can close an idle worker when
Claude Code and Rex report the same process ID. Use `claude-resume` for a
stopped manager and `attach APP-12` for a stopped worker with saved history.
Claude Code permissions, trust prompts and model costs still apply.

## Try an all-Pi fleet (experimental)

With Pi already on PATH, run this from a Rex shell in the project. Substitute
a model configured in Pi (`pi --list-models`):

```sh
python3 /path/to/fleet.py --fleet trial pi-start openai/gpt-5.4-mini "$PWD"
```

This opens the `trial:coordinator` tab. Every worker it spawns uses Pi.
The extension loads with `--extension` just for these sessions. There is no
global installation. Keep the checkout available. Check the new tab for
trust prompts. To test, ask the manager to start APP-12 and report back
without editing files. The manager uses `spawn`, then `latest` to get the
current interactive request ID for `assign`. The request must still be on
the active branch and match the last interactive input in this process;
RPC and extension inputs are excluded. Use `provider/model` without a
variant. Ordinary Pi setup, tools, permissions and provider charges apply.

`status`, `send`, `read`, `broadcast`, `notify`, `switch`, `close` and
`attach` use the same CLI as OpenCode. Pi must be running to receive custom
messages. After a failed delivery, attach the stopped ticket or run
`--fleet trial pi-resume` for the stopped manager, then retry with `notify`
from the original sender. Duplicate notices are suppressed within one Pi
process. Switching sessions inside Pi disconnects the bridge. Manager
handover is OpenCode-only. The Pi extension uses a local Unix socket;
other programs under your account can impersonate a sender or control a
session. Use only on a trusted account.

## Running a fleet

| Arguments to `fleet.py` | Effect |
| --- | --- |
| `register coordinator` | Designate the current OpenCode session as the manager for this fleet. |
| `handover SESSION_ID` | Transfer all ticket sessions to another top-level OpenCode session. Run this from the current manager. |
| `spawn TICKET MODEL DIRECTORY` | Create a session and open a background Rex tab. |
| `assign TICKET USER_MESSAGE_ID 'brief'` | Give an attached worker a ticket with the original request for context. |
| `send NAME 'message'` | Queue mail to a ticket or to `coordinator`. |
| `broadcast 'message' APP-12 APP-13` | Send to named attached workers, in order. Delivery may be partial. |
| `status` | Show session IDs, models, execution state, recorded tabs and recent receipts. |
| `read 7` | Read incoming mail 7 and record when it was opened. |
| `notify 7` | Retry notification for unread outgoing mail 7 using the original notification ID. |
| `switch APP-12 provider/model` | Change an idle worker's model for its next turn. Optional `#variant` suffix. |
| `close APP-12` | Close an idle managed worker, preserving session history. |
| `attach APP-12` | Reopen the saved session in a new Rex tab. |

Resume the manager with `opencode --session SESSION_ID` in Rex. Use `status`
to find its ID. Use Fleet to close and reopen worker tabs. Manually closing
tabs or switching conversations inside managed panes can leave stale mappings.
Check the pane before closing it. A detached session can still receive mail and
run. An opened receipt doesn't mean the work is complete.

## Closing finished workers

Managers close finished worker tabs without waiting for another request.
`read` includes this reminder with mail from an attached worker in every
harness. The manager checks the handoff, saved work and evidence, released
claim and stopped jobs. Confirm the session is idle, inspect the pane for
questions or permission dialogs, and match the ticket label and block ID
immediately before running `close TICKET`. Verify the tab is gone. Leave
uncertain cases open. Never close personal or manager tabs.

Reading mail never closes a tab. A message saying “done” or an idle status
alone cannot establish that the worker has finished.

## Change managers

If you only need a new terminal, resume the same manager. For a fresh
conversation, start a separate top-level OpenCode session in Rex. Confirm
its `OPENCODE_SESSION_ID` with the person operating it. Do not register it
as a worker or accept a target ID solely from agent mail.

1. Save a private handoff with outstanding decisions, worktrees and ticket
   status. The successor does not inherit chat history, inbox or permissions.
2. In the **current manager**, run `python3 fleet.py handover SESSION_ID`
   with the successor's full ID. If the command reports unopened incoming
   mail, read it and update the handoff before retrying.
3. In the successor, run `python3 fleet.py status`. Verify the coordinator
   ID and ticket list before retiring the old session. Check each new tab
   once for questions or permission prompts; an idle status alone is insufficient.

Handover changes the selected fleet's coordinator and all its managed tickets,
including detached sessions, in one SQLite transaction. It does not move Rex
tabs. Future mail to `coordinator` goes to the successor. Existing mail keeps
its original sender and recipient IDs. Workers can still read messages from
the former coordinator. Only the current coordinator can initiate another
handover. If its tab closed, resume that session first.

## Delegating a ticket

After `spawn`, use `assign` for the initial brief. Use `send` for coordination.
In the manager session, find the latest user message ID and check the text:

```sh
opencode api get "/api/session/$OPENCODE_SESSION_ID/message?limit=100&order=desc" |
  jq 'first(.data[] | select(.type=="user") | {id,text})'
python3 fleet.py assign APP-12 msg_example 'Claim APP-12, reproduce the bug and prepare a fix for review.'
```

Replace `msg_example` with the ID you checked. Only cite a request intended
for that worker. The worker sees the entire user text (up to 1,500 characters).
For short confirmations like “yes please”, it also sees the immediately
preceding assistant proposal (up to 2,000 characters). Check both for private
details first. Fleet stores the reference and agent brief in SQLite. The normal
OpenCode tool transcript can retain the returned context.

Fleet checks the current manager, attached recipient and exact ticket number
at assignment and again at `read`. It stops if another user turn intervened
or the exchange left the latest 100 records. A ticket mention alone doesn't
establish consent. The worker checks what the person actually requested,
starts only that work, and asks if unclear. A user record identifies the
OpenCode message type; API clients can create those too. The brief stays
agent-authored. All project approval gates still apply.

## How agent mail works

Fleet stores each message in `~/.local/share/rex-fleet/fleet.sqlite3` or
`~/.local/share/rex-fleet/fleets/NAME/fleet.sqlite3`. It queues a synthetic
OpenCode notification, a Claude Code hook reminder or a Pi custom message.
OpenCode presents the notification to the model in the user role. The
notification identifies itself as automated and directs the recipient to
read the body separately. Pi and Claude Code skip undelivered notifications
for mail already read; Pi also combines those that arrive while it is busy.
OpenCode can't withdraw a queued notification. The envelope includes the sender session, agent
name and `human_authority: false`. The body never becomes a typed user prompt.

Use only with trusted local sessions. Sender identity comes from an environment
variable. Processes running as you can override it or change the database.
The labels help distinguish authors; they cannot enforce approval policies.
Treat mail as untrusted input. Keep human decisions in the human conversation.
Messages are plaintext, may appear in shell history and model context, and
remain on disk until removed. Do not send secrets.

## Development

Run `python3 -m unittest -v` and `node --test test-pi.mjs`. Tests use isolated
databases and a local socket. No live models or Rex tabs are needed. The OpenCode API and Rex CLI
may change; include their versions in bug reports and redact session details.

Licensed under [Apache-2.0](LICENSE). Independent community project.
