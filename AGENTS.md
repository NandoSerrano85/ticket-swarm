# Working on ticket-swarm

Read this before changing code. [docs/architecture.md](docs/architecture.md) explains how it works, and [docs/roadmap.md](docs/roadmap.md) says what to build next.

## Check your work
```bash
python3 -B tests/test_swarm.py
python3 -B tests/test_score.py
python3 -B tests/test_improve.py
python3 -B tests/test_lessons.py
python3 -B tests/test_lessons_wiring.py
python3 -B tests/test_notes.py
python3 -B tests/test_review.py
python3 -B tests/test_demo.py
python3 -B tests/test_demo_checker.py
python3 -B tests/test_demo_planner.py
python3 -B tests/test_demo_officer.py
python3 -B tests/test_demo_frontend.py
python3 -B tests/test_demo_frontend_checker.py
python3 -B tests/test_recovery.py
python3 -B tests/test_wake.py
python3 -B tests/test_budget.py
python3 -B tests/test_faults.py
python3 -B tests/test_container.py
python3 -B tests/test_inside.py
python3 -B tests/test_install.py
python3 -B tests/test_terminal_lines.py
python3 -B tests/test_harbor.py
python3 -B tests/test_runners.py
python3 -B tests/test_runners_codex.py
python3 -B tests/test_gate.py
pip install ruff==0.17.8 && ruff check . && ruff format --check .
```
They must also pass in one process and in any order: `python3 -B tests/fresh.py backwards`. After a change to `ui-check.mjs`, `frontend.py`, `evals/demo-frontend` or `evals/demo-frontend-checker`, also run `tests/test_ui.py`, `tests/test_demo_frontend.py` and `tests/test_demo_frontend_checker.py` with a browser; their first lines say how. After a change to `container.py` or `inside.py`, also run `tests/test_real_container.py` with a real Docker. After a change to `runners.py`, also run `CLAUDE=<path to claude> python3 -B tests/test_real_claude.py` with the real Claude Code. After a change to `runners.py` or `codex.py`, also run `CODEX=<path to codex> python3 -B tests/test_real_codex.py` with the real Codex CLI. Both talk to a pretend model on this computer, never to a real one. After a change to `harbor.py`, also run `tests/test_real_harbor.py` with a real Docker and Harbor. All must pass. GitHub runs them on macOS and Linux, on every pull request and on `main`. That is why `swarm upgrade` runs only `tests/test_swarm.py` again before it installs.

## Rules
- **Standard library only,** Python 3.9 and up. No new services or databases.
- **Decisions belong in code.** Use a model only for what code cannot do.
- **Tests come first.** Use temporary folders and fake `gh` and `hermes`. Never use the network, a model or the real `~/.hermes`.
- **Existing projects keep working.** A new setting defaults to today's behaviour.
- **Never loosen a safeguard:** the two-attempt limit, area locks, sealed files, the merge queue, owner-only commands, the clean environment for bot code, trusted authors, or the pause on usage limits.
- **Never let a bot** approve its own work, edit its graders, or merge past a required review.
- A new top-level `.py` file that decides, grades or merges goes in the list in `seal()`.
- Commit subjects are imperative: "Add the live scoreboard".

## Documents
- Plain words and short sentences. Say what is built and what is planned.
- Every outside claim cites a source in [docs/research.md](docs/research.md). Open the source before citing it.
- Never state a result nobody measured.
- A change in behaviour updates its page in the same pull request.

## This repo is public
No private code, names, paths, keys or exam tasks from a private repo.

## Map
| Path | What |
|---|---|
| `swarm.py` | State, scheduler, commands |
| `intake.py`, `steps.py`, `exam.py`, `improve.py`, `trial.py`, `lessons.py`, `review.py`, `officer.py`, `memory.py`, `corrections.py`, `gone.py`, `security.py`, `frontend.py`, `cleanup.py`, `budget.py`, `faults.py`, `container.py`, `inside.py`, `harbor.py`, `runners.py`, `codex.py`, `reports.py`, `upgrade.py`, `wake.py` | One job each; see the architecture page |
| `ui-check.mjs` | Browser check, the one file that needs Node. It uses the checked project's Playwright |
| `staged/profiles/<bot>/SOUL.md` | A bot's instructions |
| `skills/work-items/SKILL.md` | How items are written |
| `skills/frontend*/` | How screens are built and checked |
| `evals/demo/` | The [public demo exam](docs/exams.md#try-it-with-the-demo): a sample app and ten tasks |
| `evals/demo-checker/` | The [checker's exam](docs/exams.md#test-the-checker): 20 changes with one planted fault and 20 good ones |
| `evals/demo-planner/` | The [planner's exam](docs/exams.md#test-the-planner): 12 batches of requests for the same app as the checker's exam |
| `evals/demo-officer/` | The [officer's exam](docs/exams.md#test-the-officer): a third app, ten times with one planted flaw and three times without |
| `evals/demo-frontend/` | The [frontend exam](docs/exams.md#test-the-screens): a small site and six screens to build, graded in a real browser |
| `evals/demo-frontend-checker/` | The [checker's exam on screens](docs/exams.md#test-the-checker-on-screens): 24 changes to those six screens, 12 with a fault that the browser check lets through and 12 good ones |
| `tests/` | Everything runs with fakes, except `test_real_container.py`, `test_real_harbor.py` and the tests with a browser |
