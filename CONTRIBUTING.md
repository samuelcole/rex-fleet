# Contributing

Bug reports and small pull requests are welcome. For a bigger change, open an issue first.

```sh
python3 -m unittest        # Python 3.10+; the example's test also needs Git and Node
node --test test-pi.mjs    # Node 24 or later
```

The tests use temporary databases and local sockets. They open no Rex tabs and call no
models. If you change how a harness starts or gets mail, also try it for real in a new
fleet, and say in the pull request which versions you used.

- Keep it small. The core uses only Python's standard library, with no service or
  background process. The keeper behind `start` is opt-in.
- Don't break existing fleets. People have databases and running sessions, so add tables
  instead of changing them.
- An error should say what to do next, and a failed check should leave nothing behind.
- `doctor` must stay read-only.
- Update the docs with the code. [How it works](docs/how-it-works.md) is the map.
- After a big change to setup, repeat the [first-time test](docs/evaluation.md).

Commits written with an AI agent name it in a trailer. See [AGENTS.md](AGENTS.md).
