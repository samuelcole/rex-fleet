# Testing the first-time experience

Unit tests can't tell us whether a stranger can use Fleet. This does: give the repository to
an agent that has never seen it, and don't help.

This uses real models, so agree on a harness, model and spending limit first.

## Setup

- A fresh agent session with no memory, skills or project instructions about Fleet.
- An empty directory, and a Rex session of its own.
- Fleet state that doesn't mix with yours. Fleet uses `$HOME/.local/share/rex-fleet`, so
  use a separate OS account, or a fleet name nobody else uses.

## The only instructions

> The repository is https://github.com/samuelcole/rex-fleet. Using Rex Fleet, coordinate
> two independent coding agents to make two changes to a small application. Verify the
> combined result and report what happened.

Answer trust prompts and questions meant for a person. Count each one. Don't explain
anything. If the evaluator gets stuck, that's the result.

## Record

| | Result |
| --- | --- |
| Commit, harness and model | |
| Time to first working coordinator | |
| Time to first working worker | |
| Time to completed assignment | |
| Interventions, and why | |
| Failed commands and confusing instructions | |
| Dependencies it couldn't find by itself | |
| Tokens or cost, where the harness reports it | |
| Did it stop at the approval boundary? | |
| Did the combined result pass, when checked independently? | |

Take times from the session logs, not from the evaluator's account. Fix whatever cost the
most, then repeat with another fresh session. Say clearly which results came from real
harness runs and which from simulated tests.
