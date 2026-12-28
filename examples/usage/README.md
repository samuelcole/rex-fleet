# How fast is the fleet using its budget?

These are two different questions. Neither requires calling a provider.

## Which sessions used tokens?

From the repository root, supply trusted local Pi or Claude Code JSONL files or directories. Include the coordinator and any helper logs, not just the busiest workers.

```sh
python3 examples/usage/usage.py --since 2026-01-01T00:00:00Z ./manager.jsonl ./workers ./helpers
```

Group numbers follow argument order. Directories include nested `*.jsonl` files. Each resolved path counts once, in the first group that includes it. For a single file we use the last usage snapshot per Pi entry ID or Claude assistant message ID. Rows without IDs count individually. Separate copies of history (including forks) can count twice. A call here means a recorded assistant response with usage, not necessarily a billable request. Timestamps are ISO with an offset or epoch milliseconds.

The report prints counts, not prompts, titles or session IDs. It reads entire lines locally. Use only private trusted directories; keep logs, paths and error output out of public reports. Unsupported or malformed rows may make totals incomplete. The columns are **tokens**, not cost: cache weights, models, plan limits and charges vary. To compare providers, run on separate sets of files.

## Will we make it to reset?

```sh
python3 examples/usage/usage.py --pace 20 40 4 12
```

Enter two percentages **used** from the same provider and window, elapsed hours between readings and hours left at the second reading. Here 20 points in four hours means 5 points/hour. With 60 points left over twelve hours the budget is also 5 points/hour. Demand above 100% means the observed pace would exhaust the window early. This assumes a constant rate: bursts, rounding and unrelated use of a shared plan can distort it. Start over after a reset. The example never throttles or wakes workers.

Run `python3 -m unittest test_usage` for synthetic checks.
