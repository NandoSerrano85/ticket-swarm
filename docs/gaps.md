# Gaps

A review of this project in December 2026 against its own docs, the source of Hermes Agent 0.19.0 and published work on coding agents. It covers what stopped the bots from being accurate and cheap, what has been changed, and what is left.

**No live model run was done for this review.** The code changes have tests. Their effect on success rate and cost on real work has not been measured. The [exams](exams.md) and `swarm score` are how to find out.

## Fixed

| Gap | Why it matters | What changed |
|---|---|---|
| Nothing checked that a proof tests the change. The planner was told it must "fail today", but no code looked | In one study, 46% of the passing checks repair agents relied on also passed on the buggy code [1] | Code takes the change out and runs the proof again. If it still passes, the work goes back |
| Hermes tells every worker to end coding tasks by blocking for review. The swarm read that as a failure and paid for a new plan | Finished work could be thrown away | Treated as finished. The bots are told to complete |
| An open pull request was only watched for merged or closed. `review` is on by default, so red CI and review comments waited for you | In 33,596 agent pull requests, those not merged had more CI failures [2]. METR notes that agents in its test could not act on feedback as a person would [3] | CI failures, conflicts and `/swarm` comments are fixed on the same pull request, up to three rounds |
| A new worktree has no installed packages | Every builder worked out the install again, or failed | A `setup` command runs before any bot starts |
| A check already failing on main was blamed on the builder | Two attempts and a new plan spent on someone else's bug | Code tries the check on the old code. If main is broken, it plans that fix, then checks the item again with no bot |
| One flaky check cost a whole attempt | Same | Run twice before it counts, and the checker is told |
| Nothing recorded what an item cost | You cannot reduce what you do not see. Runs of the same task can differ up to 30 times in tokens [4] | `swarm score` shows cost by item and bot, cache share and waste |
| Exam cost ignored cached tokens and counted output like input | Cost comparisons were wrong | Tokens are weighted by price. Do not compare cost with older runs |
| Bots carried tools they never use | Sent again on every call | A short tool list for each bot. Sizes are below |
| Failure messages kept only the last 1,500 characters | The error is often higher up, so the bot runs everything again | The lines that name an error, then the end |
| Only deleted tests were noticed | Agents also skip or weaken them [5] | New skips and lost assertions go to the checker |
| Both attempts used the same model | In one study the best mix of a strong and a weak model matched the strong one for about 60% of the cost [8] | With `--fast`, a failed first attempt goes to a second builder on the strong model |
| No exam tasks, and each had to be made by hand | Nothing could be measured | `swarm exam draft` makes one from a merged commit |
| One extra pass was enough to say "keep" | A small gap is often luck. Setup alone moved scores by 6 points in one benchmark [6] | `compare` says how likely luck is |
| A plan file with the wrong type of value crashed the scheduler on every pass | Everything stopped, with no message | Reported as an invalid item |
| The pull request showed only the goal and proof | You had to redo the checking | It lists size, risks and what the checker tried |

### Tool and prompt size

Measured with `hermes prompt-size` on Hermes 0.19.0, with no web search key set. This is sent with every call, although a cache makes repeats cheaper.

| Bot | Before | After | Change |
|---|---|---|---|
| planner | 80.4 KB | 51.7 KB | -36% |
| builder | 72.0 KB | 43.9 KB | -39% |
| checker | 78.3 KB | 50.9 KB | -35% |
| officer | 42.5 KB | 42.5 KB | +0% |

The builder was given image viewing afterwards, so that it can look at its own [screens](frontend.md). That added 0.9 KB, which is not in the table.

## What to do next

In this order. The first two decide whether the rest is worth doing.

1. **Make 20 or more exam tasks** from your own merged work, and run them. Anthropic suggests starting with 20 to 50 tasks drawn from real failures [7]. The small edits to the bots' instructions made here have not been through an exam either.
2. **Watch `swarm score` for two weeks.** Look first at work that never became a pull request, then at the costliest items.
3. **Stop runaway runs.** Accuracy often peaks at middling cost, and the most expensive runs mostly repeat file views and edits [4]. Once you know your normal cost, end a run at about three times that and plan again. The builder's limit is 200 turns for every item, however small.
4. **Run bots in a container.** This is the largest open risk. Bots run as you and can read your files. Hermes can run its terminal in Docker, with the network off if you like. The harness's own proofs and checks would have to move inside too, and Hermes does not record the folder for those sessions, so cost by item would need another key.
5. **Start the app for the checker.** For projects with [`frontend`](frontend.md) settings, it now gets screenshots at three sizes and the command that starts the app. It still has to start the app itself.
6. **Test the tests more deeply on risky paths,** by making small faults in the changed lines and expecting a failure. Taking the change out shows that a test notices the change, not that it notices every mistake.

## Looked at and left out

- **A generated map of the repo on every card.** Overviews in context files did not help agents, and context files raised cost by over 20% [9]. The planner now names the files that matter for that one item instead.
- **More checkers.** The strongest of eight review agents found only about a third of known defects [10], so more of the same check buys little. Checks in code come first.
- **More builders at once.** See "When not to use a swarm" in [research.md](research.md).
- **Changing when Hermes compresses a session.** `threshold: 0.65` in the bots' config does nothing for models under a 512K window, because Hermes raises it to 0.75. It is harmless, so it stays until an exam shows a better value.

## Sources

arXiv, METR and OpenAI pages could not be opened from where this review ran. Items marked * were read through search results that quote them, not in full. Check them before you rely on an exact number.

1. [Validation Evidence in LLM Repair Agents](https://arxiv.org/abs/2607.28871)*, arXiv:2607.28871.
2. [Where Do AI Coding Agents Fail?](https://arxiv.org/abs/2601.15195)*, arXiv:2601.15195.
3. [Many SWE-bench-Passing PRs Would Not Be Merged into Main](https://metr.org/notes/2026-03-10-many-swe-bench-passing-prs-would-not-be-merged-into-main/)*, METR, 10 March 2026.
4. [How Do AI Agents Spend Your Money?](https://arxiv.org/abs/2604.22750)*, arXiv:2604.22750.
5. [ImpossibleBench](https://arxiv.org/abs/2510.20270)*, arXiv:2510.20270.
6. [Quantifying infrastructure noise in agentic coding evals](https://www.anthropic.com/engineering/infrastructure-noise), Anthropic.
7. [Demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents), Anthropic.
8. [An Empirical Study on Strong-Weak Model Collaboration for Repo-level Code Generation](https://arxiv.org/abs/2505.20182)*, arXiv:2505.20182.
9. [Evaluating AGENTS.md](https://arxiv.org/abs/2602.11988)*, arXiv:2602.11988. Another study found that such files cut run time, so this is not settled: [arXiv:2601.20404](https://arxiv.org/abs/2601.20404)*.
10. [CR-Bench-v2](https://arxiv.org/abs/2611.02566)*, arXiv:2611.02566.

Hermes behaviour was read from the published `hermes-agent` 0.19.0 package, and the parts used here were run against it.
