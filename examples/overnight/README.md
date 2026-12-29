# Overnight checks

Run a JSON plan once with Python 3.10+ on macOS or Linux. No fleet, daemon or
installation required. Save this as `plan.json` and replace the example dates
with your window (include UTC offsets):

```json
{
  "last_start": "2030-02-05T04:00:00+00:00",
  "stop": "2030-02-05T05:00:00+00:00",
  "tracks": [
    {"start": "2030-02-04T22:00:00+00:00", "jobs": [
      {"lane": "device", "argv": ["python3", "--version"]},
      {"lane": "cpu", "argv": ["python3", "-c", "print(2 + 2)"]}
    ]},
    {"start": "2030-02-04T22:00:00+00:00", "jobs": [
      {"lane": "device", "priority": -1, "argv": ["python3", "-c", "print('ready')"]}
    ]}
  ]
}
```

From this directory:

```sh
python3 overnight.py plan.json ./queue 2>results.jsonl
python3 -B -m unittest
```

- Tracks run concurrently, each in list order even after failures. A lane
  (Python identifier) allows one command at a time across runners using the
  same private local queue directory. Lower integer priority goes first
  (default 0), then registration order. No preemption. Don't edit queue files;
  empty lock files persist. The next waiter removes abandoned tickets.
- Optionally set top-level `max_load` to a number to defer admission while
  the host's one-minute load average exceeds it. This is not a CPU percentage.
  Deferred jobs give up their queue position until eligible again.
- At `last_start` queued work is skipped. At `stop`, SIGINT or SIGTERM the
  runner kills its still-running command groups (SIGKILL). Checks poll roughly
  every 100 ms, not in real time. Use only trusted foreground commands that
  wait for their children and don't change process groups. Detached processes
  and abrupt runner death are outside this example's cleanup guarantees.
- Commands inherit cwd and environment, read EOF on stdin and send both
  output streams to stdout. No shell expansion. At the end, the runner writes
  JSON lines to stderr in the order it observed completion. Commands that
  finish between polls may appear out of chronological order. Each includes
  zero-based track, argv (keep secrets out), status and the subprocess code
  (negative signal number, null if not started). Runner exit: 0 for all
  successful, 1 for failed or skipped work, 2 for plan or setup errors.
