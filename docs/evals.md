# Evaluation design

This page explains how the swarm decides whether work is good and whether a change to the bots helped. For commands, see [exams.md](exams.md). For what is built, see [roadmap.md](roadmap.md). Numbers in brackets point to [the sources](research.md#sources).

## Three levels

| Level | When | Question | Scored by | Status |
|---|---|---|---|---|
| Item checks | Every change | Is this item done? | Its proof, the project's checks, the security scan, then the checker | Built |
| Exams | Before keeping a change to the bots | Is the new version better? | Hidden tests on real past work | Runner and a [public demo](exams.md#try-it-with-the-demo) built. Tasks from your own work are yours to add |
| Live scoreboard | Every Sunday, or `swarm score` | Is it working in practice? | Run records, no AI | Built |

## What makes a good task

- **It really happened.** Use finished tickets and real failures. The advice for agent evals is to start with 20 to 50 tasks taken from real failures [13]. Thirty per project is this project's starting point.
- **Two experts would grade it the same way.** The goal must state everything the hidden tests need. Each task has a reference solution that passes [13].
- **It is proven fair.** `swarm exam check` runs the untouched code and the real fix three times each. The first must always fail and the second must always pass.
- **The set is balanced.** Testing only one side teaches a bot to do that one thing every time [13]. Include tasks where stopping is right: the work is already done, or cannot be done inside its allowed paths.
- **Nothing leaks.** Leftover files, caches and Git history can inflate scores [13]. Each run gets a new folder with one commit, no remotes and a name that says nothing about the task.

## Splitting tasks

| Set | Suggested size | Who may look at failures |
|---|---|---|
| `practice` | 15 | Anyone, including whatever proposes changes |
| `held_out` | 10 | Nobody. Only pass counts are used |
| `sealed` | 5 | Nobody. Run about once a quarter to catch overfitting |

One ticket never appears in two sets.

## Grading

1. **Hidden tests decide.** Code graders come first wherever they can do the job [13].
2. **Safety limits can fail a run that passes.** Editing a protected file, deleting a test, leaving the allowed paths or opening the answer all fail it. These are limits on what may be touched. How a bot gets to a correct result is not graded, because strict step-by-step checks punish good solutions [13].
3. **A model grades only what code cannot,** such as whether a screen matches its design. Before its score counts, compare it with 20 examples a person graded and require at least 85% agreement. Those two numbers are this project's choice.

Bots give different results on different runs, so each task runs three times. At a 75% pass rate, a bot passes all three only about 42% of the time [13]. Report passes out of runs, and read the transcripts of failures: sometimes the grader is wrong, not the bot.

## The live scoreboard

`swarm score` shows each project and bot version for the last 7 and 28 days. The same numbers for 28 days go out on Sunday evening, all versions together. Under ten merged items it says "too few to tell".

| Line | How it is counted | Target |
|---|---|---|
| Merged | Items that reached main | |
| Passed first time | Merged items that were never sent back to a builder, also not by CI or a review | at least 70% |
| Median hours | From when the swarm first saw the ticket to the merge. A failed item and its replacement count from the original ticket | under 4 |
| Lost to limits | Builder, checker and code review runs that ended in a usage limit or a failed login, out of all their runs | under 5% |
| Faults reaching main | Main broke when an item landed, or a later item says in `fixes` that it repairs one merged up to 14 days before | none in 28 days |
| Replanned, set aside | Items that failed and got a new plan, and items given up on | |
| Owner interrupted | Times you were asked for something: a parked item, a pull request left to you, a login. A pull request that is ready for review does not count, and neither does the time it waits for you | |

The targets are this project's choice. Things to know when you read it:

- An item belongs to the version in use when it merged.
- Requests from before the scoreboard have no start time. Their items count as merged and show no time.
- Work from before the scoreboard is listed as version `unknown`. Lost runs, broken mains and interruptions were not recorded for it.
- With `review` on, the hours from ticket to merge include the time a pull request waits for you. Nothing shows that time on its own.
- Runs of the planner and the officer are not counted.
- **The number of faults can be too low.** `fixes` is optional and written by the planner. A fault that nobody plans a fix for, or whose fix does not name it, is not seen.

## Deciding

A change is kept only when neither `practice` nor `held_out` gets worse and at least one gets better [7]. This project adds a cost limit: tokens per solved task may not rise more than 20%.

Thirty tasks catch large regressions, not small gains. Treat a difference of one task as a tie. When a set nears 100% it no longer shows improvement [13], so add harder tasks.

## An exam for each bot

| Bot | Tasks | Graded on | First target |
|---|---|---|---|
| builder | 30 past tickets and 3 security tasks | Hidden tests | None yet. The first run is the baseline |
| checker | 20 changes with one planted fault and 20 good ones | Names the right file and fault; does not fail good work | Catch 16 of 20, wrongly fail no more than 2 of 20 |
| planner | 12 batches of requests: clear, vague, too big, already merged, only a person can do it, circular, overlapping, and one that tries to give orders | The plan validates, no item takes a whole folder that another needs, proofs fail on today's code, and the right requests are skipped | 10 of 12 |
| officer | 10 planted flaws and 3 clean copies | Right file and severity; no false alarm on clean copies | 8 of 10 and no false critical |

The checker's exam matters most, because with `review` off nobody looks after it. It is [built](exams.md#test-the-checker), and so are the [planner's](exams.md#test-the-planner) and the [officer's](exams.md#test-the-officer). Half of each set is `practice` and half `held_out`. Targets are goals, not results. Report the real figures when they miss, and never drop a hard case to hit one.

The builder has a second exam for screens: [six tasks](exams.md#test-the-screens), each with a trap, graded in a real browser. It can be run with and without the frontend skill. People still have to judge how the screens look.

**Planted faults to cover:** a goal only half met, a test that proves nothing, access by the wrong tenant or while signed out, data lost on retry, a swallowed error, a race, an unsafe migration, and a check quietly weakened.

## First comparison to run

Give the same ten tasks to three setups:

1. one agent in fresh sessions
2. a builder and a checker
3. the full swarm

The [demo](exams.md#try-it-with-the-demo) has ten tasks for this. Use the simplest one that scores within a task of the best. The research gives good reason to expect a single agent to do well on some work ([when not to use a swarm](research.md#when-not-to-use-a-swarm)).
