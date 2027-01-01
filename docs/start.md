# Start a fleet again after a restart

After a reboot, reopening the coordinator isn't enough. Its reminders and other
background scripts stopped too, and nothing says so. `start` brings back both. It's
optional, and works for Pi and Claude Code coordinators.

```sh
fleet.py --fleet my-project start          # in a Rex tab; safe to repeat
fleet.py --fleet my-project watchers       # exits 1 if anything is missing
fleet.py --fleet my-project watchers-stop  # closes no tab
```

Create the fleet first with `pi-start` or `claude-start`, then write its settings.

## Settings

Put them in `~/.local/share/rex-fleet/fleets/my-project/start.json`:

```json
{
  "model": "openai/gpt-5.4-mini",
  "watchlist": "/Users/me/private/my-project-active.txt",
  "watchers": {
    "pull-requests": ["python3", "/Users/me/rex-fleet/fleet.py", "--fleet", "my-project", "pr-watch"],
    "disk": ["bash", "/Users/me/private/disk.sh"]
  },
  "checks": {
    "Free disk": ["df", "-h", "/"]
  }
}
```

Every part is optional. `{}` only reopens the coordinator.

- **`model`**: the coordinator's expected model. The checkup says if it's running
  another. Write it as the checkup shows it. For Claude Code that's `claude-code/NAME`, and some versions
  don't report it, so it shows as unknown.
- **`watchlist`**: a file of active ticket names. It runs [reminders](sweeps.md) on them.
  Create the file first. It can be empty.
- **`watchers`**: commands that should always be running. One that finishes is started
  again, so write a loop, or a script that runs for a long time.
- **`checks`**: commands to run once at each start. Their output goes in the checkup, up
  to 500 characters each. **That goes to the coordinator's model provider**, so print
  nothing private. One that fails or takes over 20 seconds shows as `FAILED`.

Commands are lists of arguments. No shell reads them, so `~`, `$HOME` and pipes don't
work: use full paths, or put those in a script. They run in the fleet's private folder,
as the coordinator's session, so `fleet.py send coordinator` works in them.

Fleet reads only that file, and takes no other path. It must be yours, not a link, and
not writable by anyone else (`chmod 600`). **These commands run as you, without asking.**
Keep the scripts out of project checkouts, where a pull or an agent's edit could change
what runs.

## What `start` does

1. Starts the *keeper*, a small background process, if it isn't running.
2. Reopens the coordinator if it's offline. It leaves a running one alone. If the tab is
   open but not answering, it says so and doesn't open a second one: look for a prompt.
3. Prints a checkup: the coordinator and its model, each watcher, watched tickets that
   are offline, unread mail and your checks. It mails this to the coordinator only if it
   started something, because mail costs a model turn. If the coordinator can't open, one
   checkup waits for it, however often you run `start`. It exits 1 if anything is wrong.

It doesn't reopen workers. That's the coordinator's choice.

Every 15 seconds, the keeper:

- starts any watcher that stopped, at most once a minute. After three quick failures in a
  row, it mails the coordinator once and keeps trying.
- restarts them all for a new coordinator after a shift. While a shift is pending, it
  starts nothing.
- reads the settings again, and restarts a watcher whose command changed. If the file is
  broken, it leaves everything running, and `watchers` shows the error.

Fleet records each watcher's processes and when they started. If the keeper was killed,
the next one stops the old copy, and its children, before it starts another. Stopping
means `SIGTERM`, then `SIGKILL` after five seconds. If a number now belongs to a different
process, Fleet leaves it alone. Don't start the same scripts by hand as well: Fleet can't
see those.

Logs are next to the settings: `keeper.log`, and `watch-NAME.log` for each watcher. After
updating Fleet, run `watchers-stop` and `start` to use the new version.

## What it can't do

- **It doesn't start by itself.** After a reboot or logout, nothing is watched until you
  run `start`.
- **Nothing watches the keeper.** If it's killed, watchers carry on, but aren't restarted.
  `watchers` shows this only when someone runs it.
- It doesn't reopen a coordinator that closes later. Run `start` again.
- Nothing runs while the computer sleeps.
- It can't follow a process that leaves its watcher's process group, as a daemon does.
  Use commands that stay in the foreground.
- It notes a watcher's children every 15 seconds. If the keeper and the watcher are both
  killed, the next keeper can miss a child started since then. The same goes for a watcher
  started while the disk is full.
- On Linux, changing the clock also changes the start times it checks. If the keeper is
  killed and the clock then changes, the next keeper can miss the old copies.
- It knows whether a watcher is running, not whether it's doing its job. A watcher that
  hangs counts as running.
- The busy reminder can't tell a hung command from a long one. It needs an hour of
  checks, and starts over when the watcher does.
- It can't answer a trust or sign-in prompt, or change the model.
- A checkup is agent mail. It approves nothing.

## Starting at login

Fleet installs no login item. If you want one, open a Rex tab at login and run `start`
in it, using your own launchd agent or login script. `start` needs a Rex tab to open the
coordinator, so running it from launchd directly brings back only the watchers. A job
like that also runs without your shell's `PATH`.
