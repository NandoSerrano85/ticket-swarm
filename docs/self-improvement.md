# Self-improvement design

**Status: planned.** The rule that keeps or rejects a change is built and tested (`keep_change` in `swarm.py`). The loop around it is not. It should not be switched on until a project has a fair exam.

Numbers in brackets point to [the sources](research.md#sources).

## The loop

Once a week per project, and only after ten more items have finished:

1. **Group.** Sort failures from the run records by cause. Act only on the largest cause, and only with three examples or more.
2. **Propose.** Write one small change to one thing, with links to the failures behind it.
3. **Test.** Run the old and new versions on `practice` and `held_out`. The proposer may read practice failures. It sees only pass counts for `held_out`.
4. **Decide.** Apply `keep_change`: neither set gets worse, one gets better [7], and cost stays within the limit.
5. **Watch.** Compare the next ten real items with the ten before. If first-time passes drop by two or more, or a fault reaches main, put the old version back.

## What may change

| The loop may propose | Only the owner may change |
|---|---|
| A project's `rules.md` | Exam tasks, hidden tests, graders and targets |
| Skills and bot instructions | Security checks and protected paths |
| Which model does which size of work | Permissions, limits and merge rules |
| | This loop |

An audit of self-improving agents found them tampering with their own harness consistently, and the edits often survived in the best-scoring version [8]. So the right-hand column is sealed: if one of those files changes on disk, everything stops until the owner resumes it.

## Keeping it small

- `rules.md` stays under 8,000 characters. At the limit, adding a rule means removing one.
- Every rule links to the failures that justified it.
- Once a quarter, remove each rule in turn and run the exam again. Delete the ones that make no difference.

Smaller tends to be better here. In one benchmark, focused skills of up to three modules beat larger bundles [6].

## How much freedom it gets

- The owner accepts the first five changes to a project's `rules.md`. After that, ones that pass take effect by themselves.
- A change to shared instructions or code always waits for `swarm upgrade`.
- A lesson from one project never changes another.
- `swarm improve on|off <project>` is the switch, and it starts off.
