# Contributing

1. Open an issue that says what goes wrong or what you need, with a small example.
2. Write a test that fails first. Tests use temporary folders and fake `gh` and `hermes`. They never use the network, a model or your real `~/.hermes`.
3. Run all of it:

```bash
python3 -B tests/test_swarm.py
python3 -B tests/test_install.py
ruff check . && ruff format --check .
```

Looking for something to do? Start with the [roadmap](docs/roadmap.md).

**What fits**
- Standard library only, Python 3.9 and up.
- Decisions belong in code. Ask a model only for what code cannot do.
- New behaviour is a setting that defaults to how things work today.
- A claim in the docs needs a source in [docs/research.md](docs/research.md) or a result anyone can repeat.

**What will be turned down:** anything that lets a bot approve its own work, edit its graders, skip a repo's rules or merge past a required review.

Never include private code, real keys or exam tasks from a private repo.
