# Wake a Pi ticket when one check finishes

From an **attached Pi worker**, point `example` at this directory. Start one trusted command in the foreground first:

```sh
example=/path/to/rex-fleet/examples/self-wake
python3 "$example/check.py" python3 -c 'import time; time.sleep(5); raise SystemExit(7)'
```

Expect exit 7 and one self-message with the number, not the command or its output. For a long check, use a private log and let the worker go idle:

```sh
log=$(mktemp) || exit 1
nohup python3 "$example/check.py" python3 -m unittest </dev/null >"$log" 2>&1 &
echo "pid=$! log=$log"
```

Keep the log path with the ticket. The wrapper writes `Check exit:` there before attempting delivery. It returns the check's status even if delivery fails (128 + signal for a signaled child; 127 for a missing command, 126 for other launch errors). Remove the log when done. No daemon, relay or manager turn is needed.

- **Scope:** The example uses this checkout's `fleet.py` and reads the local registry for the inherited fleet and Pi session. It takes no destination. A manager shift doesn't change the ticket. Use only with trusted local processes; environment variables and mail labels aren't authentication.
- **Parking:** Here parked means detached. If the original ticket and tab no longer match at completion, the result stays in the log; check it on resume. There's no automatic replay. A task paused only by agreement still looks attached. Don't use this for such tasks. Detaching after the final check can't cancel a send already in progress.
- **Restarts and failures:** `nohup` doesn't guarantee survival across shutdown or harness cleanup. There's no job restart. Plain `send` stores mail before waking Pi. If the socket is down or delivery times out, run `python3 /path/to/rex-fleet/fleet.py read` in the same worker when it returns. Check the log too: storage may have failed. Don't resend blindly; a queued wake isn't a receipt and notices can repeat.
- **On wake:** Inspect the result once. Don't auto-reply, launch another check from the notice or treat it as approval. Existing project rules and human decisions still apply.

Run the isolated tests from the repository root:

```sh
python3 -m unittest discover -s examples/self-wake
```
