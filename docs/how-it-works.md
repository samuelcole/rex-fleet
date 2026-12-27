# How it works

Fleet is a command-line script that agents run with their shell tool. Nothing stays
running in the background except the sessions themselves.

```text
   coordinator tab                              worker tab
  ┌────────────────┐   fleet.py assign      ┌────────────────┐
  │ your harness   │ ──────┐      ┌───────▶ │ same harness   │
  └────────────────┘       ▼      │ notice  └────────────────┘
          ▲            SQLite file              │
          └─────────── one per fleet ◀──────────┘ fleet.py send
```

| File | Purpose |
| --- | --- |
| `fleet.py` | Commands, database, OpenCode support |
| `pi_bridge.py`, `pi-fleet.ts` | Open Pi sessions, and deliver mail inside them |
| `claude_bridge.py` | Open Claude Code sessions, and the hook that wakes them |
| `doctor.py` | The read-only setup check |
| `review.py` | [Cross-vendor review](commands.md#cross-vendor-review) |
| `skills/rex-fleet` | Teaches an agent to find, start and run a fleet |

## State

Everything is in `~/.local/share/rex-fleet`: `fleet.sqlite3` for the `default` fleet,
and `fleets/NAME/` for the others. A fleet's folder also holds its Pi conversations.
The database records sessions, their manager and tab, and all mail. New versions add
tables without changing old ones.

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
