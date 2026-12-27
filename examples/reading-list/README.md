# Example: a reading list

A small web page with three features missing. Three workers build one each, at the
same time, and a coordinator puts them together.

![The page before the tickets, with its controls turned off, and after, sorted by title](before-after.png)

*Before and after. The second picture uses the reference solution in
`test_first_run.py`. A real fleet's page looked the same.*

| Ticket | Feature | What it shows |
| --- | --- | --- |
| [APP-1](app/tickets/APP-1.md) | Filtering | A plain, independent ticket |
| [APP-2](app/tickets/APP-2.md) | Sorting | A decision that's yours: the worker has to ask |
| [APP-3](app/tickets/APP-3.md) | Keyboard navigation | Another independent ticket |

You need Rex and one harness (check with `python3 fleet.py doctor`), plus Git and Node.
There are no packages to install.

## Run it

1. From the Rex Fleet checkout, in a Rex tab:

   ```sh
   python3 examples/reading-list/setup.py
   ```

   This copies the app to `~/rex-fleet-example` as a new Git repository, with a worktree for
   each ticket. Give it another path to put it elsewhere.
2. Run one of the commands it prints to start a coordinator.
3. Open the coordinator's tab, and answer any trust prompt. Paste in the
   [prompt](PROMPT.md), with a model in place of `WORKER_MODEL`. The three tickets are
   small and precise, so try an inexpensive model.
4. Watch the worker tabs open, and look inside them. The coordinator will ask how the list
   should be sorted at first.
5. When it reports back, open `~/rex-fleet-example/app/index.html`. Filter, sort, and use
   the arrow keys. Then tell it whether to merge.

With Claude Code, the copy includes a `.claude/settings.json` that allows Fleet, the
checks and a few Git commands without asking. You may still have to trust each folder, and
allow the coordinator's `git switch` and `git merge`.

## A real run

On December 27, 2026, with Pi 1.12.0 on macOS, Claude Sonnet 5.6 as the coordinator and
three Claude Haiku 5.5 workers:

- It took 2 minutes 22 seconds from sending the prompt to a combined branch that passed
  every check. That includes answering the question about sorting within seconds.
- The three workers ran at the same time. The person sent two messages: the prompt and the
  answer.
- The coordinator stopped and asked before merging into `main`.
- Pi put the usage at about $0.18 in API prices, nearly all of it the coordinator's. The run
  used a subscription.

This was one run, by someone who already had Rex and Pi set up. The person was played by
the agent that built the example.

## Check it yourself

```sh
cd ~/rex-fleet-example/app
node checks/check.js          # all three, and together
node checks/check.js APP-1    # one ticket, in its worktree
```

The checks cover what the features do, not how the page looks, so do open it.

## Start again

Close the example's tabs, then:

```sh
python3 examples/reading-list/setup.py --reset
```

This deletes the copy and makes a new one. It only deletes folders it made. Each run
uses a new fleet name (`example-2`, and so on), because the old fleet keeps its tickets and
history. [Uninstall](../../docs/setup.md#uninstall) explains how to remove those.
