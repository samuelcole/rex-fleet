# Rex Fleet

**Give your coding agents a middle manager.**

Run independent coding sessions across models and providers. Each worker gets
its own terminal, conversation and assignment. A coordinator hands out the work,
collects the results and brings you the decisions that need you.

Open any worker's tab to see what's happening or take over.

```text
Rex
├── coordinator    You talk to this one. It plans, assigns and checks.
├── app-12         Implements a change with Claude
└── app-13         Reviews a change with GPT
```

[Rex](https://www.superlogical.com/rex) is a terminal whose tabs keep running when
you disconnect. Agents can open and read those tabs from the command line. Rex
Fleet is a small Python script that uses this to run a team. It's an independent
community project, and an early one.

## Why use it?

**Instead of subagents:** a subagent lives inside its parent's session and
usually reports back once. A Fleet worker is a full session. You can open it, talk
to it, switch its model, close it and pick it up again tomorrow. It can use its own
subagents too.

**Instead of a row of terminal tabs:** separate tabs don't know about each other,
so you carry every message between them. In a fleet, agents send each other mail,
the coordinator tracks who has which ticket, and you have one conversation to
follow.

| Fleet does | Your coding agent does |
| --- | --- |
| Opens, closes and reopens workers' tabs | Writes, tests and commits the code |
| Delivers mail and wakes the recipient | Runs the models, on your existing accounts |
| Records tickets, sessions and who manages them | Applies its own permissions and trust prompts |
| Labels mail as coming from an agent, not from you | Creates worktrees and follows your project's rules |

There's no service, account, telemetry or Python package to install. Fleet itself
makes no model calls. The sessions it opens do, and that can cost money.

## What works with what

You need **[Rex](https://www.superlogical.com/rex/docs/installation)**, **Python
3.10+** and at least one of these. Pi and Claude Code can [share a fleet](docs/commands.md#worker-harnesses).
OpenCode runs in its own fleet.

| | Pi | OpenCode | Claude Code |
| --- | --- | --- | --- |
| Status | In daily use, and the most tested | The original version, less tested now | Experimental |
| Mix model providers in one fleet | Yes | Yes | No, Claude models only |
| Change a worker's model | `switch` | `switch` | `/model` in its tab |
| Hand over to a new coordinator session | [Yes, with a shift](docs/commands.md#change-coordinators) | Yes | No, resume the same one |
| Tried with | 1.12.0 | 2.6.7 | 2.1.358 |

Fleet has only been tried on macOS, with Rex 1.0.1. Linux might work. Native
Windows won't, because Pi and Claude Code fleets need Unix sockets.

## Set it up

### Ask your coding agent

Paste this into Pi, Claude Code or OpenCode, in your project and in a Rex tab:

> Set up Rex Fleet for this project using the instructions at
> https://github.com/samuelcole/rex-fleet. Check my existing tools and model
> configuration, explain anything missing, and help me start a coordinator. Don't
> assign work yet.

Agents: follow [docs/setup.md](docs/setup.md).

### Or do it yourself

```sh
git clone https://github.com/samuelcole/rex-fleet.git
cd rex-fleet
python3 fleet.py doctor
```

`doctor` changes nothing. It checks Python, Rex and your harnesses, and says how to
fix what's missing. Fleet runs from the checkout, so there's nothing else to install.
[Setup](docs/setup.md) covers each harness, the optional skill, updating and
uninstalling.

## Your first fleet

The [reading list](examples/reading-list) is a tiny web app with three tickets:
filtering, sorting and keyboard navigation. Three workers build them at once, and
one has a question for you. It needs Git and Node, but no issue tracker or
GitHub account.

```sh
python3 examples/reading-list/setup.py
```

This makes a throwaway copy in `~/rex-fleet-example`. It then prints the command
that starts your coordinator, and the prompt to give it. Small, inexpensive models
are enough: in our [first run](examples/reading-list#a-real-run), it took under three
minutes.

For your own project, start a coordinator there and tell it what you want done:

```sh
python3 fleet.py --fleet my-project pi-start openai/gpt-5.4-mini ~/code/my-project
python3 fleet.py --fleet my-project claude-start sonnet ~/code/my-project
```

With OpenCode, ask a session in a Rex tab to run
`python3 /path/to/fleet.py --fleet my-project register coordinator`.

A ticket can be anything with an ID like `APP-12`. Fleet doesn't connect to a tracker.

## Running agents well

Opening more sessions is easy. Getting work you can trust out of them takes some
management. We wrote down what we learned:

- **[How we manage agents](docs/managing-agents.md):** the practices, the reasons for
  them, and which ones Fleet enforces. Useful without Fleet too.
- **[MANAGER.md](MANAGER.md):** the checklist a coordinator follows.
- **[Optional reminders](docs/sweeps.md):** check for unanswered reports, idle tickets, offline tabs, hung commands and sessions left open after a merge.
- **[Starting again after a reboot](docs/start.md):** one command for the coordinator and its background watchers.

## Before you rely on it

- **Mail is not authentication.** Any program running as you can forge a sender or
  read the messages, which are stored as plain text. Use Fleet on an account you
  trust, and keep secrets out of mail.
- **Approval rules are instructions, not locks.** [Merge relays](docs/commands.md#one-merge)
  are off by default and also require written project permission. Fleet checks
  the owner and head, not whether the person said yes. Keep branch protection and
  harness permissions in place.

## More

[Commands](docs/commands.md) ·
[Setup](docs/setup.md) ·
[Troubleshooting](docs/troubleshooting.md) ·
[How it works](docs/how-it-works.md) ·
[Contributing](CONTRIBUTING.md)

Licensed under [Apache-2.0](LICENSE).
