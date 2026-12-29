# Check for idle capacity

From an attached Pi coordinator, give `python3 idle.py /private/path/plan.json --minutes 120` a private local JSON file containing `{"jobs":[]}`. Replace the list with local background job PIDs (not monitors). Update it atomically as jobs start or finish. A missing PID counts as finished; a reused PID or zombie can falsely keep a job active. Unlisted jobs and remote builds are invisible. Verify real jobs before acting.

The foreground process samples all attached Pi and native Claude Code sessions including the Pi coordinator every five minutes, not just watched tickets. It prints cumulative sampled seconds by state. Busy means at least one busy session, **not** productive work. Changes and gaps over ten minutes count as unsampled. With no busy session, missing status or a broken plan gives an unknown sample, not a claim of idleness. Native workers require mixed harness support. A mismatched process or missing adapter is unknown, not idle. Restart after a shift. Maximum run: 36 hours.

Add `--send` to mail this coordinator after 15 minutes of idle or unknown samples. Reminders are limited to one an hour, never while a prior reminder remains unread. An interruption after storing mail can require `notify` on that message. No worker gets instructions. Check outstanding decisions and authorization before doing anything.

For a deliberate pause, set `blocked_until` to a Unix timestamp up to an hour ahead and `reason` to a nonempty private note in the same file. The idle clock starts over after that hold. Stop the process for longer planned downtime. No model calls are needed for sampling.
