Coordinate the three tickets in tickets/ as a Rex Fleet. Use WORKER_MODEL for
every worker.

- Spawn one worker each for APP-1, APP-2 and APP-3. Their worktrees already
  exist, next to this directory: ../app-1, ../app-2 and ../app-3. Use absolute
  paths.
- Assign each worker its ticket file. Ask it to edit only the file the ticket
  names, run its check, commit, and report the commit to you.
- When a worker has a question for me, ask me here with a recommendation, then
  pass on my reply with the answer command.
- When all three are done, make a branch called combined from main in this
  directory, merge the three branches into it, and run node checks/check.js.
- Show me what changed and the check results, and tell me to open index.html.
  Don't merge into main until I say so.
