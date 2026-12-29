# Schedule approved work

Run `scheduler.py` from the current Pi coordinator. With mixed harness support, native Claude Code workers share `limit claude-code N` with Pi's `claude-code/MODEL` workers. Fleet checks the native session ID and process against the Rex tab. If `claude agents --json` omits the live model, Fleet uses the verified native session's recorded launch model and marks it **configured; unverified** in the queue, dispatch log and assignment. An in-session model change may be invisible. Do not queue work that requires proof of the exact active model on such a worker. If a sending scheduler or a worker reading a brief observes a model or verification-source change, the job enters `reconcile`. Losing metadata again does not clear it, even after a restart. Inspect the worker and any prior work, then cancel and explicitly queue a fresh brief if appropriate. A previously dispatched job in this state stops new dispatch until reconciled. A preview does not alter reservations. Without either model, the worker only counts toward capacity. An uncertain session or process match stops dispatch. This optional local queue uses the existing private fleet registry. All attached sessions must report status. No worker creation, model switching, automatic approvals, merges, or session cleanup. A queued brief is an ordinary assignment, not a human reply. Never queue an action reserved for a person, or a step awaiting a decision. Inspect the actual project gates before queuing and before recording completion. Only use trusted local sessions with the same access to this fleet as the coordinator.

```sh
# The provider is the part of the Pi model name before the slash.
python3 scheduler.py limit example 3
python3 scheduler.py add build /private/brief.txt --priority 10
# Assuming build returned job 1, not a mail number:
python3 scheduler.py add check /private/check.txt --after 1
python3 scheduler.py status
python3 scheduler.py run                        # preview one choice
python3 scheduler.py run --minutes 180 --send   # foreground; check once a minute
```

`add` authorizes automatic dispatch to that attached ticket, session, block and model. One outstanding job per ticket. Keep private briefs outside source control. Repeat `--after ID` to require several earlier jobs. Highest priority first, FIFO for ties. To save capacity for later, set `--earliest UNIX_SECONDS` or lower a limit. Each provider defaults to zero. `limit example 0` stops new dispatch to that provider, not work already assigned. Stop the foreground process to stop polling. The run is bounded to 36 hours and dispatches at most one assignment per minute per process. Use one process per fleet.

Limits count the coordinator, running reservations (including tests and reviews), other busy attached sessions, and attached tickets with unread mail, once each. Limits are not token meters. Allow headroom for review processes, unrelated sessions and provider aliases. Out-of-band work can start between probes; use the queue for all assignments during a run. Unknown attached status stops the run. A detached ticket is not eligible. Check `status`, outstanding mail, background jobs and session identities before restarting.

The coordinator verifies evidence and explicitly records transitions. A session becoming idle, a PR changing state or a worker saying it finished is not enough. To supersede a queued instruction, block it **before** sending new directions. For example:

```sh
python3 scheduler.py block 1 'Waiting on an external build until tomorrow'
# Another eligible ticket can take the slot on the next tick.
python3 scheduler.py resume 1 'Build available; safe to repeat original brief'
# After the worker has received the assignment and results have been verified:
python3 scheduler.py done 1 'Verified the expected artifact and test receipt'
```

`resume` queues the **same brief again**. For non-repeatable work, reconcile the actual state and cancel instead. `cancel ID REASON` retires a reservation, not the worker or its processes. Verify they have stopped first. Cancelled dependencies never qualify; replace their dependants explicitly. `block` requires the assignment to have been read. `cancel` withdraws an unread scheduled brief; it cannot undo a read. Fleet refuses to switch or detach a worker with a running reservation and checks the model, session, block and handoff again when the worker reads the brief. Use the same Fleet version in every session. Do not change models outside Fleet during a run. Record a long block only when the worker actually stops; never rotate a worker waiting for its own checks. No transition closes a session.

Reservation and assignment mail commit together. If notification fails, resolve the stored mail number in `status` and use Fleet's `notify` for the same unread message, not another job. Check unread assignments before a shift. A pending handover stops scheduling. After a completed shift or undo the new coordinator must reconcile running jobs, retire stale queued work, set limits and authorize new briefs. Historical `done` records remain evidence, not new approvals.
