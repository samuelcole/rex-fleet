# How we manage agents

These practices came from running several coding agents at once on real projects. You
can use them with any tool. The [checklist](../MANAGER.md) turns them into steps for
a coordinator, and you can take the parts that suit you.

## The practices

**One session per ticket.** A session with one job has a clear finish and a history
that makes sense later. When it's done, close it. The next ticket starts fresh.

**A worktree for each worker.** Two agents editing one directory overwrite each other
and test each other's half-finished work. Keep separate anything else that can differ
between branches, such as virtual environments.

**Different models for different jobs.** Use a strong model to plan and to judge, and a
cheaper one for well-described work.

**Someone else reviews.** An agent that wrote a change tends to believe in it. Ask a
different session, ideally a different model, and give it the change rather than the
author's account of it. Use a fresh reviewer for each pull request, keep it for the
rechecks, then close it. The coordinator checks commits and logs, not claims.

**Get a one-off second opinion.** [`review`](commands.md#review) asks a fresh session to
assume the change is wrong and find how. If you have tokens with another vendor, use its
model: models from one vendor can share blind spots. That's a suggestion, and one vendor
is enough. Reviews cost tokens, so run one once, on the final head.
Check each finding against the code before fixing it. The commit trailers that name the
author can be wrong. If a provider refuses, the change isn't reviewed: never disguise a
brief to get it past a provider's filter.

**Say which decisions are yours.** Write down what needs a person: merging, releasing,
spending, installing, parking or abandoning unfinished work. Approval for one doesn't cover the next.
Medium and big choices come to you before anything is built, with options, costs and a
recommendation. Everything else should go ahead without you.

**Budget the machine, not only the tokens.** Five workers can start five builds. Decide who
may run expensive jobs, queue the rest, and stop starting tickets when finished ones are
waiting for review. Give any limit an end time, so it doesn't outlive its reason.

**Finish before starting.** Every open pull request keeps a session open, and every
open session needs some of your attention. Aim for a handful of each. New ideas go in
the backlog and don't jump the queue. An agent that suggests moving work to a later
release should give its size and a concrete reason.

**Zoom out regularly.** Each worker adds what its ticket asks for, and nobody is asked
whether the whole still makes sense. After each release, have one owner look at the
[whole system](../MANAGER.md#look-at-the-whole-system) and say what can go.

**Combine before the expensive checks.** Workers run quick, focused tests. Put
compatible changes together, then run the full suite once on exactly what will land. A
pass on one commit says nothing about another. Sort tests that didn't pass into failed,
not run and skipped.

**Write decisions down outside the chat.** Long conversations get compacted, and
details vanish. Put decisions on the ticket or in a handoff file when they're made. Once
a day, check that none were lost and that open work still follows them.

**Expect interruptions.** Machines restart and usage limits hit. A ticket should always say
what's done, where it is and what's next, so that another session can continue.

**Show the [whole list](../MANAGER.md#asking-the-person) every time you ask.** Include
all open questions, each with a recommendation. Start at 1. Keep numbers stable and
append new questions until the person answers. Even after a partial answer, restart
at 1 with everything still open.

**Plan unattended work backwards.** Start from when you'll be back. Leave time for
combining and checking, set aside anything blocked, and aim to come back to one decision:
merge or hold.

## What Fleet enforces

Most of this is instructions that agents follow, and sometimes don't.

| Practice | Fleet checks it | Agents have to do it |
| --- | --- | --- |
| One session per ticket | A ticket ID can be used once per fleet | Keeping to the ticket |
| Only the coordinator assigns | At `assign`, and again at `read` | Not starting work from other mail |
| Relayed answers | They come from the current coordinator | Quoting the person truthfully |
| Mail between fleets | Only a coordinator can send it, and only as plain mail | Treating it as a request, keeping private details out, telling the person |
| Don't close a busy worker | It must be idle | Checking that the work is saved |
| Separate worktrees | No | Creating them and staying in them |
| Merges need a person | No, it only says so in the mail | Asking. Use branch protection as well |
| Independent review | `review` starts a fresh session, from another vendor if you named one, and doesn't count a refusal | Running it, honest trailers, checking findings |
| Budgets and queues | No | All of it |
| Saving decisions, numbering questions | No, only reminders | All of it |

Senders aren't authenticated either. See [Trust](how-it-works.md#trust).

## Case study: Skink

[Skink](https://github.com/samuelcole/skink-gecko) is a browser built from Firefox's
source, and it's developed with Fleet. Its public pull requests show the rules changing as
problems came up:

- **Each merge made the other finished PRs out of date,** and each of those then needed a
  20–30 minute build and another approval.
  [#100](https://github.com/samuelcole/skink-gecko/pull/100) kept approval separate for each
  PR, but tests and lands them together.
- **How one session manages the others wasn't written down.**
  [#214](https://github.com/samuelcole/skink-gecko/pull/214) added a guide, without adding
  any permission.
- **Work stopped while the person was away,** because every ticket needed a fresh yes.
  [#221](https://github.com/samuelcole/skink-gecko/pull/221) let the manager start ready
  tickets itself. Every merge still needs a person.
- **People had to answer twice,** once to the manager and again in the worker's tab.
  [#230](https://github.com/samuelcole/skink-gecko/pull/230) let workers accept a quoted
  answer, alongside Fleet's `answer` command
  ([Fleet #9](https://github.com/samuelcole/rex-fleet/pull/9)). It still can't approve a
  merge.
- **Decisions could get lost in long conversations.**
  [#255](https://github.com/samuelcole/skink-gecko/pull/255) added a check at the end of
  the day and before compaction. As the PR says, "Nothing enforces it."
- **Ideas were discussed, then dropped.**
  [#257](https://github.com/samuelcole/skink-gecko/pull/257) has managers file them
  straight away, without starting work on them.

The authority of agents grew one step at a time, and merging stayed with a person.

## Start small

You don't need all of this. Begin with one coordinator, two workers, separate worktrees
and one rule: nothing merges without you. Add the next practice when you feel the
problem it solves.
