# How it works

Fleet is a command-line script that agents run with their shell tool. Nothing stays
running in the background except the sessions themselves, unless you turn on
[`start`](start.md), which adds one process to keep your watchers running.

```text
   coordinator tab                              worker tab
  ┌────────────────┐   fleet.py assign      ┌────────────────┐
  │ your harness   │ ──────┐      ┌───────▶ │ worker harness │
  └────────────────┘       ▼      │ notice  └────────────────┘
          ▲            SQLite file              │
          └─────────── one per fleet ◀──────────┘ fleet.py send
```

| File | Purpose |
| --- | --- |
| `fleet.py` | Commands, database, OpenCode support |
| `pulls.py` | [PR ownership](commands.md#pull-request-ownership), GitHub inventory and session checks |
| `pi_bridge.py`, `pi-fleet.ts` | Open Pi sessions, and deliver mail inside them |
| `claude_bridge.py` | Open Claude Code sessions, and the hook that wakes them |
| `workers.py` | [The workers line](commands.md#the-workers-line), from session status, transcripts and processes |
| `keeper.py` | [`start`](start.md): reopen the manager, and keep its watchers running |
| `sweep.py`, `idle.py` | Optional [reminders](sweeps.md) and [capacity checks](capacity.md) |
| `doctor.py` | The read-only setup check |
| `review.py` | [Review](commands.md#review) |
| `skills/rex-fleet` | Teaches an agent to find, start and run a fleet |

## State

Everything is in `~/.local/share/rex-fleet`: `fleet.sqlite3` for the `default` fleet,
and `fleets/NAME/` for the others. A fleet's folder also holds its Pi conversations.
The database records sessions, their manager and tab, and all mail. New versions add
tables without changing old ones.

### Pi shifts

A [shift](commands.md#change-coordinators) stores a private handoff snapshot and
candidate session ID in the fleet database. A candidate isn't a worker. It can only
exchange plain mail with the coordinator, which calls it `successor`. Acceptance
and undo each use one SQLite write transaction for the shift record, coordinator ID
and tab, every ticket's owner (even closed tickets), and every unread coordinator
message. Send and read use the same lock. Mail IDs, senders and held deadlines stay
intact. Opened mail stays with its reader. Notices are best effort after commit; a
stale notice may arrive, especially on older extensions. Check `status` and `read`.
Unread mail between the two managers can come back to its sender this way, marked as
its own mail.

Former managers keep their history but can't manage or message workers. Scripts
that inherited their session ID can still `send coordinator` (including `--later`)
to the current manager. Fleet can't distinguish a script from its parent. It doesn't
move or stop jobs, revoke account access or prevent actions outside Fleet.

## Mail

`send`, `assign` and `answer` store the message, then notify the recipient. The notice
says it's automated and tells the recipient to run `read`. The message body never
becomes a typed prompt, and Fleet never types into a terminal.

- **OpenCode** gets a synthetic message through its API. The model sees it in the
  user role, and it can't be withdrawn once queued.
- **Pi** gets a custom message from Fleet's extension, over a Unix socket. A busy
  session gets its mail between steps, combined into one message.
- **Claude Code** gets a system reminder from a background hook (`asyncRewake`), which
  waits on a Unix socket. It listens for up to 24 hours from the session's start or
  its last completed turn. After that, tell the session to run `read`.

An idle Pi or Claude Code session waits for five seconds without new mail, or 30 seconds
at most, so a burst wakes it once. Mail that's already been read doesn't wake it. If a
Pi run stops or compacts before the model answers, the notice is sent again, so one can
arrive twice. A queued notice doesn't prove that the agent saw it. `status` shows when mail
was opened.

A session can send mail to itself, so a background script it started can wake it. The
notice and `read` say it's the session's own mail, not a person's words or an approval.

A coordinator can [message another fleet's](commands.md#message-another-fleet). The sender's
command opens the other fleet's database, stores the message for whoever is coordinator
there, records which fleet it came from and sends the notice. It takes one fleet's lock
at a time, so two coordinators can write to each other at once. A Pi coordinator that
was closed asks for this mail when it reopens, and Claude Code finds its marker.

### Held mail

Every notice starts a model turn, which is costly in a long session. `send --later`
stores the mail, readable at once, but holds its notice. The recipient gets it with its
next run. If nothing else wakes it, the first notice becomes due after **five
minutes** by default. That wake includes newer pending notices; they don't reset
the first deadline. This is not a delivery guarantee: the session must be running
and normal idle and burst delays still apply. `status` shows unread held mail.
Plain `send`, `assign` and `answer` are never held.

To change the delay for new Pi or Claude Code mail, set `REX_FLEET_LATER_SECONDS`
in the **sender's** environment (1–86400 whole seconds). For example, prefix a
`send --later` command with `REX_FLEET_LATER_SECONDS=1800` for the old delay.
No receiver restart is needed to change this setting. Existing mail keeps its
stored deadline across retries and restarts, but can join an earlier wake.

- **Pi** adds it to a run that's already going, or to the next one. A reopened session
  asks for its held mail again.
- **Claude Code** adds it to the next prompt, including turns Claude Code starts itself
  (`UserPromptSubmit`), or to the wake-up for other mail. A busy session doesn't get it
  between steps. It's kept on disk while the session is closed. The time limit relies
  on the same background hook, with the same 24-hour limit.
- **OpenCode** can't hold mail, so `--later` delivers it normally and says so.

When you change a Pi session's model in its tab, Fleet saves it and reopens the session
on it. A tab opened before Fleet did this needs `/reload` once.

Sessions opened before Fleet added held mail need reopening. Until then, Pi delivers
`--later` mail normally, and Claude Code doesn't add it to your prompts.

## Trust

Every message carries its sender's session and name, and `human_authority: false`. These
labels help agents tell each other apart from you. They're not security:

- A sender's identity comes from an environment variable. Any program running as you can
  change it, edit the database or use the sockets.
- Messages are plain text. They can appear in shell history and model context, and they
  stay on disk until you delete them. Don't send secrets.
- Agents are told to treat mail as untrusted input. Nothing forces them to.

[How we manage agents](managing-agents.md#what-fleet-enforces) lists which rules Fleet
checks and which depend on the agents.
