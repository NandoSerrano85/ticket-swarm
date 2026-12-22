# Exams

This page is the how-to. The reasoning is in [evals.md](evals.md).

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
