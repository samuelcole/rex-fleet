# Optional coordinator reminders (Pi)

A coordinator can read a question, get interrupted and forget to reply. `sweep.py`
checks the last exchange with each listed Pi ticket. Nothing starts automatically.
Polling uses SQLite and local Pi status sockets, not a model. Sending a reminder
can wake the coordinator and spend model tokens.

From the **current Pi coordinator's shell tool**, in the rex-fleet checkout, put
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
pauses checks. Missing, detached, non-Pi and differently managed tickets are
ignored, as are tickets without direct mail with this coordinator. The script
can't infer a hold, a finished task or a background job from a tab's state.

- A worker's latest report without a later reply qualifies after ten minutes,
  even if read, unless read while the worker is currently busy. `send --later`
  isn't treated as a question; unread deferred mail also suppresses state alerts.
- With the same latest mail, offline qualifies after five observed minutes and
  idle after thirty. These timers start over on a new run, new mail, removal from
  the list, a status timeout or a change of state. If new mail arrives during
  a status check, the next poll starts a fresh timer. A single check can't
  establish either duration.
- The coordinator gets one bundle at most every fifteen minutes. A stored sweep
  mentioning that last message suppresses further reminders for it, even after a
  restart or status change. New direct mail makes the ticket eligible again.

Reminders contain ticket names and mail numbers, not message contents. They
aren't approval or instructions to restart anything. Check `status`, `read`,
background jobs and holds before acting. The script never sends to workers or
manages tabs. It stops on a pending shift or change of coordinator; start a new
run after handoff. Already stored unread reminders transfer like other mail.
If notification fails after storage, use `read` to check the inbox.
