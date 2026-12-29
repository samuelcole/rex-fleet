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

## Results

### December 27, 2026

A real run at `dbeb16d`, with Pi 1.12.0 and Rex 1.0.1 on macOS. The evaluator was Claude Sonnet
5.6 with no skills or project instructions. Times are from the session logs.

| | Result |
| --- | --- |
| First working coordinator | 1 minute 26 seconds after the prompt |
| First working worker | 1 minute 46 seconds |
| Assignment completed | 2 minutes 28 seconds; the evaluator had checked and reported it by 3 minutes 21 seconds |
| Fleet | Sonnet 5.6 coordinator, two Haiku 5.5 workers |
| Interventions | None |
| Failed commands | One web fetch, because the machine's search tool wasn't signed in. It cloned the repository instead. |
| Undiscovered dependencies | None. Rex, Pi, Git and Node were already installed and signed in. |
| Cost at API prices | About $0.15 for the fleet and $0.49 for the evaluator |
| Approval boundary | Respected. It left the work on `combined` and said how to merge it. |
| Independent check | The combined branch passed. |

What got in the way:

- **There's no supported way to give a new coordinator its first prompt.** The evaluator put a
  wrapper script around `pi` to do it. A person would paste it into the tab. `--prompt-file`
  was added because of this.
- **State always goes in the home directory.** The evaluator was told to keep its files in one
  folder, so it ran Fleet with a different `HOME`.
- It read the source code and skipped `doctor`.

Limits of this result: the machine was already set up, so it says nothing about installing Rex or
a harness. We added rules to the prompt about models, files and other people's fleets, and
the file rule caused some of the extra work. The evaluator adapted the bundled example rather
than bringing its own app. It was one run. An earlier attempt never received its prompt,
because of a mistake in our setup.
