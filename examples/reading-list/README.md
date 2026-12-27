# Example: a reading list

A small web page with three features missing. Three workers build one each, at the
same time, and a coordinator puts them together.

![The page before the tickets, with its controls turned off, and after, sorted by title](before-after.png)

*Before and after. The second picture uses the reference solution in
`test_first_run.py`, so yours may differ.*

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
