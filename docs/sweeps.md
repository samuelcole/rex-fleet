# Optional coordinator reminders

A coordinator can read a question, get interrupted and forget to reply. `sweep.py`
checks the last exchange with each listed ticket, and looks for any worker that has been
busy for an hour or is still open after its pull requests merged. It works for Pi and
Claude Code. To keep it running, and bring it back after a reboot, use
[`start`](start.md). Otherwise nothing starts automatically.
Polling uses SQLite, local status checks and `gh` reads, not a model. Sending a reminder
can wake the coordinator and spend model tokens.

From the **current coordinator's shell tool**, in the rex-fleet checkout, put
only active ticket names in a private file outside the repo. Use one file per
fleet. For example:

```sh
printf '%s\n' task-1 task-3 > "$HOME/.example-active"
python3 sweep.py "$HOME/.example-active"
```

That previews one check without mailing anyone. For repeated checks, launch a
bounded background job explicitly so the coordinator's shell tool returns and
Pi can deliver mail. For example, in a shell that supports background jobs:

```sh
log=$(mktemp) || exit 1
nohup python3 sweep.py "$HOME/.example-active" --minutes 120 --send </dev/null >"$log" 2>&1 &
printf 'Sweep PID %s, log %s\n' "$!" "$log"
```

Keep the PID and check the private log for errors. To stop early, verify the PID
still belongs to this job before using `kill PID`. If the shell reaps background
jobs, use a single check instead; don't block the coordinator with a long poll.

The script inherits the fleet and session. It checks immediately, then every
five minutes for less than the given duration (maximum 36 hours). A worker status timeout skips that ticket for this pass; other errors stop the sweep.
Omit `--send` to preview throughout; previews aren't stored and can repeat.
No scheduler, background service or recovery on exit is included.

**Remove parked tickets from the file.** It's reread on each pass. Emptying it
leaves only the busy and merge checks, which cover every attached worker. Missing, detached,
OpenCode and differently managed tickets are ignored, and tickets without direct mail
with this coordinator get only those two. The script
can't infer a hold, a finished task or a background job from a tab's state.

- A worker's latest report without a later reply qualifies after ten minutes,
  even if read, unless read while the worker is currently busy. `send --later`
  isn't treated as a question; unread deferred mail also suppresses state alerts.
- With the same latest mail, offline qualifies after five observed minutes and
  idle after thirty. These timers start over on a new run, new mail, removal from
  the list, a status timeout or a change of state. If new mail arrives during
  a status check, the next poll starts a fresh timer. A single check can't
  establish either duration.
- **Any attached worker, listed or not,** qualifies after sixty minutes busy on one
  stretch, in case a command hung. New mail doesn't restart this clock, and neither does
  a status timeout. An idle or offline check does, and so does a new run. A short pause
  between checks goes unseen. There's one reminder for each stretch.
- **Any attached worker, listed or not,** qualifies thirty minutes after the last of its
  pull requests merged, if none is open and it isn't busy. Its pull requests are the ones
  recorded with [`pr-own`](commands.md#pull-request-ownership), even after `pr-release`.
  There's one reminder for each merge. With no record, or when GitHub can't be read, it
  says nothing. Before the first `pr-track`, note that `close` then needs a live owner
  for every open pull request in the tracked repositories.
- The coordinator gets one bundle at most every fifteen minutes. A stored sweep
  mentioning that last message suppresses further reminders for it, even after a
  restart or status change. New direct mail makes the ticket eligible again.

Reminders contain ticket names and mail numbers, not message contents. They
aren't approval or instructions to restart anything. Check `status`, `read`,
background jobs and holds before acting. The script never sends to workers or
manages tabs. It stops on a pending shift or change of coordinator; start a new
run after handoff. Already stored unread reminders transfer like other mail.
If notification fails after storage, use `read` to check the inbox.
