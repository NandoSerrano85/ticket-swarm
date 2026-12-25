# Exams

This page is the how-to. The reasoning is in [evals.md](evals.md).

## Try it with the demo

`evals/demo` has a small invented app, a lending shed for tools, and ten tasks for the builder. No code of yours is needed.

```bash
swarm exam demo              # adds the project "demo", which is off, and its tasks
swarm exam check practice    # proves the tasks are fair, with no AI
swarm exam check held_out
swarm resume                 # accepts the new tasks
swarm pause
swarm exam run demo          # 30 runs with your bots and your model quota
swarm exam results demo
```

Eight tasks ask for a change: three wrong results, two new commands, a data file that must survive a full disk, checks on input, and a waiting line. In two the right answer is to stop: one is already done, and one cannot be done in the files it allows. Six are in `practice` and four in `held_out`.

- **It is public, so nothing in it is secret.** A model may have seen it. Use it to learn how exams work and to compare setups. Only tasks from your own repo tell you about your own work.
- `swarm exam check` cannot prove that stopping is right. For these two tasks `tests/test_demo.py` does. It also shows that 23 changes that only look right do not pass.
- No bot of this swarm has a published score on it yet.
- **It may be too easy to compare good setups.** One fresh agent that is not part of the swarm got only the goals and solved all eight, once each. So the goals say enough, but where everything passes, nothing shows which setup is better.
- To remove it, move `projects/demo` and its ten folders in `evals/tasks` away, then run `swarm resume`.

## Make your own

An exam task is one real, finished ticket: the repo as it was before the work, and tests the bot never sees.

```
~/.hermes/swarm/evals/tasks/practice/export-csv/
  task.json
  hidden/files/tests/test_export.py     laid over the result before grading
  hidden/grade.sh                       exit 0 only if the goal is met
  solution.patch                        the real fix, used only to prove the task is fair
```

```json
{"project": "my-app", "base": "<commit before the work>", "kind": "build", "minutes": 60,
 "item": {"goal": "Customers can export their orders as CSV", "proof": "python3 -m unittest tests.test_export",
          "area": ["app/export.py", "tests/test_export.py"], "blocked_by": [], "size": "S"}}
```

The quickest way to a task is a commit you have already merged that changed both code and tests:

```bash
swarm exam draft my-app <commit> "python3 -m unittest tests.test_export"
```

Its tests become the hidden tests, the rest becomes the solution, and it is checked for fairness. Then edit the goal in `task.json`: it must say what the hidden tests expect. Start with 20 tasks or more.

1. Split tasks into `practice`, `held_out` and `sealed`. Tune only on what `practice` shows you. Run `sealed` rarely.
2. `swarm exam check practice` proves each task is fair: untouched code must fail and the real fix must pass.
3. Run `swarm resume` to accept the new tasks, then `swarm pause`.
4. `swarm exam run my-app` tests the bots you have installed. It uses your model quota, at most 60 runs a week, and continues where it stopped.
5. Change a prompt or model, run it again, then `swarm exam compare my-app <old> <new>`. It says keep only if neither set got worse, one got better and cost did not jump. It also says how likely the gap is to be luck. With few tasks, that is often very likely.

An exam gives the builder one attempt, so it does not show what the strong builder adds. Use `swarm score` for that.

Bots get a copy with no Git history. A bot that opens the exam folder, the solution or the original repo fails that run.

Kinds `check`, `plan` and `audit` test the other bots with a `card.md` and a `solution.txt`. The format is at the top of `exam.py`.

Your tasks contain your code. `.gitignore` keeps them out of this repo.
