# Troubleshooting

Start with `python3 fleet.py doctor`, in a Rex tab. Then run
`python3 fleet.py --fleet NAME status`, and look at the tab itself. Most stalls are a
prompt waiting for an answer.

## The new tab opened, but nothing happens

Open it. It may be asking you to trust the folder, sign in or allow a command. Claude
Code's trust prompt starts on "No, exit". If you exited by mistake, run `claude-resume`
for the coordinator, or have the coordinator `attach` the worker.

## The tab never opened

Fix the error Fleet printed, then run the same `pi-start` or `claude-start` again. For a
worker, have the coordinator run `attach TICKET`, since the ticket is already registered.

## "Fleet already exists"

That name has a coordinator. Reopen it with `pi-resume` or `claude-resume`, or choose
another name.

## REX_BLOCK isn't set

Rex sets `REX_BLOCK` in each tab. If your shell doesn't have it, you're not in Rex.

If only OpenCode's shell tool is missing it, OpenCode's shared background service
probably started somewhere else. Get the value by running `echo $REX_BLOCK` in the
coordinator's tab before you open OpenCode there. Then ask the coordinator to put
`REX_BLOCK=VALUE` in front of its `spawn` and `attach` commands.

## "runs inside a fleet session"

You ran an agent's command in your own shell. Ask the coordinator to run it. `doctor`,
`fleets`, `status` and the start and resume commands work from your shell.

## A worker didn't get its mail

`status`, run by the sender, shows whether the mail was opened. If the worker's tab is
closed, reopen it with `attach TICKET`. Then have the original sender run `notify NUMBER`.
That works until the mail is read. You can also tell the worker to run `read`.

- **Pi:** switching conversations inside the tab disconnects it from the fleet.
- **Claude Code:** hooks must be on, and the listener stops after 24 hours without a turn.

## A tab was closed by hand

Pi and Claude Code: `attach TICKET`, or the resume command for the coordinator.
OpenCode workers still count as open, so `attach` refuses. Their session is safe. Reopen it
with `opencode --session SESSION_ID`, using the ID from `status`.

## `close` refuses

The worker is busy, or Fleet can't match its process to the tab. Look at the tab. If it's
finished and `close` still refuses, close it in Rex yourself.

## After a restart

Rex can bring back tabs, and each harness keeps its conversations. Check `status` and the
tabs before reopening anything, so that you don't run the same session twice.
Reminders and other background scripts don't come back by themselves. [`start`](start.md)
reopens the coordinator and restarts them.

## Reporting a bug

Include the output of `doctor` and the exact command and error. Remove project names,
session IDs and anything private first.
