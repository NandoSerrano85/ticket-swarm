# Security

## What to know before you run it
- Bots run commands as your user. The path limits, protected files and seal catch mistakes and make tampering visible. They do not contain a determined attacker.
- Text in issues, tickets, code and web pages can carry instructions aimed at the bots. They are told to treat it as information, and only listed `authors` can start work, but no prompt fully prevents this.
- With `"review": false`, code reaches main with no person looking. Use branch protection, CI and a deploy approval as further layers. The swarm never overrides them.
- Bot-written code and your checks run with a cleaned environment: variables that look like tokens, keys or passwords are removed. Files on disk are still readable, unless the project runs its proofs and checks [in a container](docs/configuration.md#run-proofs-and-checks-in-a-container). The bots can [work in one](docs/configuration.md#let-the-bots-work-in-the-container) too, and your [push gate can run in one](docs/configuration.md#your-gate-in-the-container). Without those they run outside. The browser check, `dependency_check`, `setup` and exams stay outside also then.
- Bots [on Claude Code](docs/configuration.md#what-a-bot-on-claude-code-can-do) write only where its sandbox lets them, and what they write runs later without it, in proofs and checks. They can read most of your files and reach any host that speaks through its proxy. Your [push gate](docs/configuration.md#your-push-gate) is yours, but it reads what they wrote, such as a `Makefile`, and so can run it. What the gate, the proof and the checks run is not in the bot's sandbox. Where it is not in a container either, it can change git's settings, and git starts the programs that they name later with your tokens.
- Bots [on Codex CLI](docs/configuration.md#what-a-bot-on-codex-cli-can-do) write only in their folder and have no network, unless you give it. The swarm commits their work. They can read most of your files.
- On Linux, a single file that either sandbox closes [can be read after it is replaced](docs/configuration.md#a-closed-file-that-is-replaced).
- The security officer sends package names and versions to OSV. It sends no code.

## Reporting a problem
Please use GitHub's private vulnerability reporting on this repo, not a public issue. Never include real keys or private code.
