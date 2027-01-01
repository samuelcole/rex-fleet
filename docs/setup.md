# Setup

For people, and for agents setting Fleet up on someone's behalf.

**Agents:** work through the steps in order. Explain what's missing and ask before
installing anything, signing in or changing global configuration. Never answer a trust
or permission prompt for the person. Starting a coordinator assigns no work, so stop
once it's running. If the person also asked for work to begin, pass their instructions
with [`--prompt-file`](commands.md#starting-with-a-prompt).

## 1. Get a checkout

```sh
git clone https://github.com/samuelcole/rex-fleet.git
```

Ask where to put it if there's no obvious place. Keep it outside the project you're
working on, and don't move it while a fleet is running. Below, `fleet.py` stands for
`python3 /absolute/path/to/rex-fleet/fleet.py`.

## 2. Check the machine

```sh
fleet.py doctor
```

Run it in a Rex tab, since that's where the fleet will live. Only lines marked `FIX`
stop you. One working harness is enough. If the shell isn't in Rex, the person needs to
[install Rex](https://www.superlogical.com/rex/docs/installation) or open their agent
in a Rex tab.

## 3. Start a coordinator

Pick a name for the fleet: lowercase letters, digits and hyphens. Use the harness and
model the person already uses, and ask if that isn't clear.

### Pi

```sh
fleet.py --fleet my-project pi-start openai/gpt-5.4-mini ~/code/my-project
```

Run it in any Rex shell. `pi --list-models` shows the models you can use. The
coordinator opens in a new tab with Fleet's extension loaded for that session only.
Pi normally runs commands without asking, so think about what the project gives it
access to.

### Claude Code

```sh
fleet.py --fleet my-project claude-start sonnet ~/code/my-project
```

Run it in any Rex shell. Use a Claude Code model name such as `opus` or `sonnet`, with no
provider. **Open the new tab.** In a folder that's new to Claude Code, it asks whether
to trust it, and the selected answer is "No, exit". Workers in new worktrees may ask
too.

Claude Code also asks before running commands. To let it use Fleet without asking
each time, the person can add a rule to the project's `.claude/settings.local.json`:

```json
{"permissions": {"allow": ["Bash(python3 /absolute/path/to/rex-fleet/fleet.py:*)"]}}
```

Fleet passes its hooks to these sessions with `--settings` and leaves your global
settings alone. It needs hooks turned on, and a version with `claude agents --json`.

### OpenCode

Start `opencode` in a Rex tab, in the project. Ask that session to run this with its
shell tool, which is how Fleet learns the session's ID:

```sh
fleet.py --fleet my-project register coordinator
```

OpenCode doesn't get a Fleet system prompt. Ask the coordinator to follow the
[manager checklist](../MANAGER.md#asking-the-person): whenever it asks you for
decisions, show all open questions together. Start at 1, keep numbers stable and
append until you answer. After even a partial answer, restart at 1 with everything
still open.

`opencode models` shows the models you can use. If it warns that `REX_BLOCK` isn't
set, OpenCode's background service didn't get the tab's environment, and `spawn` won't
be able to open tabs. See [Troubleshooting](troubleshooting.md#rex_block-isnt-set).

## 4. Check that it's running

```sh
fleet.py --fleet my-project status
```

Then try the [example project](../examples/reading-list), or tell the coordinator what
to work on. For a quicker check of mail alone, ask it to:

> Spawn APP-1 and APP-2 in this directory. Assign APP-1 to ask APP-2 for one reply and
> report it to you. No edits.

## The skill (optional)

The [rex-fleet skill](../skills/rex-fleet/SKILL.md) lets you say "check the fleet" from
any project. Without it, point an agent at that file when you need it.

Link it for one project, or for all of them. Run this from the Fleet checkout:

```sh
# One project. Pi and OpenCode read .agents/skills. Claude Code reads .claude/skills.
mkdir -p ~/code/my-project/.agents/skills
ln -s "$PWD/skills/rex-fleet" ~/code/my-project/.agents/skills/

# Every project
mkdir -p ~/.agents/skills
ln -s "$PWD/skills/rex-fleet" ~/.agents/skills/
```

For Claude Code, use `.claude/skills` in place of `.agents/skills`. A link contains
a path on your machine, so don't commit it. Then start a new session, or use `/reload`
in Pi.

## Update

Record the current commit before updating. Every fleet sharing the checkout
gets the new CLI and Claude Code hook messages on its next invocation.

```sh
git -C /path/to/rex-fleet rev-parse HEAD
git -C /path/to/rex-fleet pull --ff-only
```

Existing registries gain `merge_repos`, `merge_quotes` and `merge_withdrawals`
on next use. No reset is needed. [Merge relays](commands.md#one-merge) start **off**. Open sessions
can still have old instructions. Before opting in, refresh both ends at a safe
break (`/reload` for Pi, or close and reopen under project rules). Refresh
long-running watchers with `watchers-stop` and `start`. Don't mix versions
for a landing. If instructions disagree, stop and ask.

To roll back, pause landings in **every** affected fleet and alert owners.
Reconcile in-flight merges and run `pr-relays OWNER/REPO off` for each enabled
repository before restoring the recorded commit. Otherwise old quotes can
survive ownership changes under an older CLI. Refresh sessions and watchers
again. Keep the tables and mail history; older versions ignore the extra
tables. Versions without `merge_withdrawals` cannot see a wait recorded before
a relay. Keep relays off there. Don't reuse old quotes after upgrading again.

## Uninstall

1. Finish or save the work, then close the fleet's tabs.
2. Remove any skill links you made, such as `rm ~/.agents/skills/rex-fleet`.
3. Delete the checkout.
4. Fleet's records are in `~/.local/share/rex-fleet`. Deleting that folder removes
   every fleet's mail **and the saved conversations of its Pi sessions**. OpenCode
   and Claude Code keep their own history.

To remove one fleet, close its tabs and delete `~/.local/share/rex-fleet/fleets/NAME`.
