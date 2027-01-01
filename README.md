# ticket-swarm

Four [Hermes Agent](https://github.com/NousResearch/hermes-agent) bots that turn tickets into tested pull requests, or into merged code if you allow it. You add an issue. They plan it, build it, check it and deliver it.

The builder and the checkers can also [run on Claude Code or Codex CLI](docs/configuration.md#bots-on-claude-code-or-codex-cli). Hermes is still needed.

Plain Python decides what starts, what counts as done and when to stop. The bots only do the parts that need a model.

> **Early version.** The harness has an automated test suite, but it has little real-world mileage. Start with a small repo you can afford to break, and keep `review` on.

## How it works

```mermaid
flowchart LR
  A[Issue, ticket file or note] --> B[Planner splits it into small items]
  B --> C{Code checks the plan}
  C -- problem --> B
  C -- ok --> D[Builder writes a test and the change]
  D --> E{Security scan, proof and your checks}
  E -- fails --> D
  E -- passes --> F{Checker tries to break it}
  F -- fails --> D
  F -- passes --> G[Merge main in, test again, open a pull request]
  G --> H[You merge, or code does]
```

| Bot | Job | Not allowed to |
|---|---|---|
| **planner** | Turns requests into small items, each with a command that proves it is done | approve or start work |
| **builder** | Writes one item in its own git worktree | push, merge or leave its paths |
| **checker** | Tries to break the change and compares it with the original request | edit files |
| **swarm-reviewer** (optional) | Reads the code of a change and is told nothing about how it was made ([how](docs/bots.md#swarm-reviewer)) | edit files |
| **officer** | Audits each repo weekly for security problems and drafts the fixes | use the internet or a shell |

The checker, reviewer and builder limits are instructions backed by checks on the result. The officer simply has no web or shell tools.

**What keeps it honest**
- An item gets two attempts, one new plan, and is then set aside. Five failures in a row pause the project.
- Items that touch the same files never run together. Each repo has a merge queue, and what is tested is exactly the commit that lands.
- A proof that also passes without the change is rejected, so a green test means something. A check that was already failing on main is not blamed on the builder.
- Every change is scanned for secrets and unsafe settings before its code runs. Risky changes are checked twice.
- A change to a protected file is rejected, and any change to the harness, its rules or its exams stops everything until you resume it.
- When an item changes a screen, code notices, opens it in a real browser and rejects it for accessibility, speed and layout faults ([how](docs/frontend.md)).
- A usage limit causes one pause, not hundreds of retries. The number of parallel bots follows free processor, memory and disk, and projects take turns.
- When Docker is off or a login fails for a moment, work waits and goes on by itself. It does not count against the bots.
- Bots keep no memory of their own. Each project has its own rules, checks and notes, and nothing passes between projects. If a bot reports a problem with the swarm itself, only you see it, without the project's name ([how](docs/self-improvement.md#problems-that-bots-report)).

## Install

You need macOS or Linux, Python 3.9+, git, [`gh`](https://cli.github.com) signed in, and Hermes Agent 0.19.0 or newer set up with a model. No Python packages.

```bash
git clone https://github.com/NandoSerrano85/ticket-swarm && cd ticket-swarm
python3 install.py                 # add --deliver discord to get messages in chat
hermes gateway restart
```

The installer adds four Hermes profiles (five with `--fast`), a `swarm` command and one schedule. It stops if you already have profiles with those names. `python3 install.py --uninstall` moves everything it added aside.

By default every bot uses your Hermes model. A strong planner with a cheaper builder can cost far less ([research](docs/research.md)): `--strong <model> --fast <model>`. Work the cheap builder fails at then goes to a second builder on the strong model.

For chat messages, put a bot token of its own in `~/.hermes/profiles/planner/.env`. The installer copies model keys only.

## Use

```bash
swarm new my-app ~/code/my-app     # then edit ~/.hermes/swarm/projects/my-app/harness.json
swarm on my-app
swarm resume                       # turn the scheduler on
swarm parallel 3                   # optional: how many items may run at once

swarm inbox my-app "Let customers export their orders as CSV"
swarm status
```

Settings, sources of work and several repos per project are in [docs/configuration.md](docs/configuration.md). There is a filled-in [example](examples/my-app).

**Automatic merging** is off for new projects. When you trust it, set `"review": false`. Code will then merge anything that passes, with nobody looking. If your main branch deploys, that change goes live.

## Documentation

| Page | Answers |
|---|---|
| [Architecture](docs/architecture.md) | What happens to a request, and what happens when something fails |
| [The bots](docs/bots.md) | What each one does and cannot do |
| [Configuration](docs/configuration.md) | Every setting, sources of work, several repos |
| [Frontend work](docs/frontend.md) | How screens are kept accessible, fast, right on every size and not generic |
| [Exams](docs/exams.md) | How to test a change to the bots |
| [Gaps](docs/gaps.md) | What was missing, what is fixed and what to do next |
| [Evaluation design](docs/evals.md) | What makes a fair test, and an exam for each bot |
| [Self-improvement](docs/self-improvement.md) | How the swarm may test one small change to its bots a week. It starts off |
| [Roadmap](docs/roadmap.md) | What is built, what is next, and when it counts as done |
| [Research](docs/research.md) | Why it is built this way, with sources, and when not to use a swarm |

## Exams

`swarm exam` tests the bots on past work from your own repos, using tests they never see, so you can tell whether a new prompt or model is better. `swarm exam demo` adds a small sample app with ten tasks, so you can try it without any of your own. `swarm exam demo checker`, `swarm exam demo planner` and `swarm exam demo officer` do the same for those three bots, and `swarm exam demo frontend` adds six screens that are graded in a real browser. `swarm exam demo frontend-checker` adds 24 changes to those screens for the checker to judge. `swarm exam harbor` writes your build tasks [for Harbor](docs/exams.md#use-the-tasks-with-harbor), so you can run other agents on them. See [docs/exams.md](docs/exams.md).

## Security

Bots run as your user on your machine. **This is not a sandbox.** Bots [on Claude Code](docs/configuration.md#what-a-bot-on-claude-code-can-do) use its sandbox, which limits where they write and is not a security boundary. Bots [on Codex CLI](docs/configuration.md#what-a-bot-on-codex-cli-can-do) use its sandbox, which is not a guarantee either. For anything sensitive, use a separate user, machine or container. A project can run its proofs and checks [in a container](docs/configuration.md#run-proofs-and-checks-in-a-container) and let most of [its bots work in one](docs/configuration.md#let-the-bots-work-in-the-container). Both are off until you set them, and no real model has worked in it yet. Issue text ends up as code, so only people you list in `authors` can start work from GitHub. More in [SECURITY.md](SECURITY.md).

## Develop

```bash
python3 -B tests/test_swarm.py && python3 -B tests/test_install.py
```

See [CONTRIBUTING.md](CONTRIBUTING.md). Coding agents should start with [AGENTS.md](AGENTS.md).

MIT licensed. Not affiliated with Nous Research.
