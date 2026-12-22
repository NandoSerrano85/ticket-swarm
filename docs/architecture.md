# Architecture

One scheduler, written in plain Python, runs every two minutes. It reads state, moves each item one step and exits. Bots never talk to each other. They read a card, do one thing and finish.

## Life of a request

| Step | Who | What must be true to go on |
|---|---|---|
| Intake | `intake.py` | The request is new or changed, and comes from a trusted author or your own folder |
| Plan | planner | Each item has a goal, a proof command, a narrow area, known blockers and a size of S or M |
| Prepare | `steps.py` | The project's `setup` command worked in a fresh checkout |
| Build | builder | The change is committed, inside its area, with no tests deleted and no protected file touched |
| Verify | `steps.py`, `security.py` | The scan is clean, the proof passes, the proof fails with the change taken out, and the project's checks pass. For screens, the browser check too |
| Check | checker | A pass verdict that answers every security note. Risky changes need two |
| Publish | `steps.py` | Main is merged in, the proof passes again and the repo's own pre-push hook passes |
| Merge | you, or `steps.py` | CI is green, no review is required, and main has not moved since the last test |

## When something goes wrong

| Problem | Response |
|---|---|
| Proof, check or review fails | Back to the builder once, with the reason |
| Second failure, or the bot asks a question | The planner makes one different plan |
| That fails too | The item is set aside and other work goes on |
| A project check fails on main too | The builder is not blamed. A fix for main is planned, and the item is then checked again with no bot |
| A check fails once and passes on a second run | It counts as a pass and the checker is told |
| CI fails, main conflicts or you ask for a change on an open pull request | Fixed on the same pull request, up to three rounds |
| A crash, a missing verdict or no answer from GitHub | Retried after 30 minutes, then 1, 2 and 4 hours |
| Usage limit or expired login | One pause for everything |
| Five items fail in a row | That project pauses for a day |
| GitHub requires a person's review | The project pauses and you are told. The rule is never overridden |
| Harness, rules or exams changed on disk | Everything stops until you run `swarm resume` |

## Files

| File | Job |
|---|---|
| `swarm.py` | State, scheduler and the command line |
| `intake.py` | Issues, notes and ticket files become checked plans |
| `steps.py` | Verify, publish and merge, each in its own process |
| `frontend.py`, `ui-check.mjs` | Browser check of changed screens |
| `security.py` | Pattern scan of every change |
| `officer.py` | Security news, dependency checks and audits |
| `memory.py` | Notes each project keeps |
| `exam.py` | Lays out, runs and grades exams |
| `reports.py` | Status, scores and scans |
| `upgrade.py` | Installs a newer version and goes back |
| `measure.sh` | Free processor, memory and disk |
| `staged/profiles/` | The four bots' instructions |
| `skills/frontend/`, `skills/frontend-review/` | How to build and how to check screens |
| `skills/work-items/` | How to write a good work item |

## State

Everything lives in `~/.hermes/swarm`, and only the scheduler writes `state.json`. Deleting it forgets which requests were handled, so keep it.

How many bots run at once is the lowest of: free cores less two, free memory less 4 GB at 2 GB per bot, a learned ceiling that starts at 2 and never passes 12, and each project's `max_builders`. The ceiling rises after five clean items in a row and falls under load. Nothing new starts with less than 10 GB of free disk.

Why it is built this way: [research.md](research.md).
