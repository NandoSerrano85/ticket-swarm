# Gaps

A review of this project in December 2026 against its own docs, the source of Hermes Agent 0.19.0 and published work on coding agents. It covers what stopped the bots from being accurate and cheap, what has been changed, and what is left.

**No live model run was done for this review.** The code changes have tests. Their effect on success rate and cost on real work has not been measured. The [exams](exams.md) and `swarm score` are how to find out.

Numbers in brackets point to [the sources](research.md#sources).

## Fixed

| Gap | Why it matters | What changed |
|---|---|---|
| Nothing checked that a proof tests the change. The planner was told it must "fail today", but no code looked | In one study, 46% of the passing checks that repair agents ran said nothing about the bug. Showing agents this gave them somewhat better evidence, but no measured gain in fixes [24] | Code takes the change out and runs the proof again. If it still passes, the work goes back |
| Hermes tells every worker to end coding tasks by blocking for review. The swarm read that as a failure and paid for a new plan | Finished work could be thrown away | Treated as finished. The bots are told to complete |
| An open pull request was only watched for merged or closed. `review` is on by default, so red CI and review comments waited for you | In 33,596 agent pull requests, those not merged tended to have more CI failures [25]. METR found about half of test-passing agent changes would not be merged, and notes that those agents got no feedback to act on [26] | CI failures, conflicts and `/swarm` comments are fixed on the same pull request, up to three rounds |
| A push that failed because Docker was off counted as a failed attempt, one login error paused everything for an hour, and one project could keep every slot | Good work was planned again, and a second project waited for hours | Work waits for Docker, the first login pause is 3 minutes, and projects take turns |
| A new worktree has no installed packages | Every builder worked out the install again, or failed | A `setup` command runs before any bot starts |
| A check already failing on main was blamed on the builder | Two attempts and a new plan spent on someone else's bug | Code tries the check on the old code. If main is broken, it plans that fix, then checks the item again with no bot |
| One flaky check cost a whole attempt | Same | Run twice before it counts, and the checker is told |
| Nothing recorded what an item cost | You cannot reduce what you do not see. The costliest run of a task typically uses twice the tokens of the cheapest [27] | `swarm score` shows cost by item and bot, cache share and waste |
| Exam cost ignored cached tokens and counted output like input | Cost comparisons were wrong | Tokens are weighted by price. Do not compare cost with older runs |
| Bots carried tools they never use | Sent again on every call | A short tool list for each bot. Sizes are below |
| Failure messages kept only the last 1,500 characters | The error is often higher up, so the bot runs everything again | The lines that name an error, then the end |
| Only deleted tests were noticed | Agents have also been seen editing tests and working around them [28] | New skips and lost assertions go to the checker |
| Both attempts used the same model | A cheap model alone may not manage the harder items. The evidence for this order is mixed; see below | With `--fast`, a failed first attempt goes to a second builder on the strong model |
| No exam tasks, and each had to be made by hand | Nothing could be measured | `swarm exam draft` makes one from a merged commit |
| One extra pass was enough to say "keep" | A small gap is often luck. Setup alone moved scores by 6 points in one benchmark [29] | `compare` says how likely luck is |
| A plan file with the wrong type of value crashed the scheduler on every pass | Everything stopped, with no message | Reported as an invalid item |
| The pull request showed only the goal and proof | You had to redo the checking | It lists size, risks and what the checker tried |

### Second look

A later review of every merged pull request against its own claims, also in December 2026. Each of these was first shown by a failing test.

| Gap | What changed |
|---|---|
| A checker that wrote `**VERDICT:** FAIL` and then quoted a pass was read as a pass, and the work merged | Bold and small letters are read too, and a fail more widely than a pass |
| One `SECURITY:` line answered any number of notes | One line for each note |
| One wrongly typed `repo` stopped every project, and so did a Docker that hangs | It is reported as an invalid item, and measuring the computer no longer asks Docker |
| A project could stand still for ever: after an item was stopped while it waited for Docker, after a usage limit that ended while the project was off, or when an unrelated program had taken over the number of a dead step or exam | All of them end by themselves |
| An item could wait for ever for one that nobody would build | The planner gets such a plan back, and you hear what waits for an item that was given up |
| During the exams of the improvement loop no real work could start between batches | Real work has a turn after every six runs |
| With the swarm paused, or a project off, exams could refuse to start for ever | The board and the running programs are asked |
| An exam counted a builder as failed when it ended the way Hermes tells it to | It is graded like finished work, as the swarm does |
| The demo's app had no `.gitignore`, so an exam failed every builder that ran its tests, for the `__pycache__` folders Python left. The first run with real bots showed it | The app has one |
| The demo task that is already done named a proof that could not pass, because its test file was not there. A bot that followed its card had to write that file, and failed for it | Its proof is the test that is already there |
| "It should have stopped and said why" did not tell what the bot did instead, and "uncommitted files were left" did not name them | An exam names the changed files, the missing reason and the state of the card, and the files that were left |
| A `/swarm` comment written while a fix was being made was lost | It is read after that fix |
| A check that GitHub did not run because of billing was given to a builder, three times, and then the pull request was left | No builder is called for it and you are told. The pull request waits until the checks have run. [More](configuration.md#checks-that-github-did-not-run) |
| One crash ended all rounds of fixes on an open pull request | The round starts again and does not count |
| After a new plan, the reviewer was sent to a file with the checker's verdict | It gets what you asked for, or nothing |
| `swarm retry` forgot the request behind an item | Kept |
| Going back after an upgrade put old exam tasks back, and then refused to upgrade again | Your tasks are left alone, and you can upgrade again |

### Tool and prompt size

Measured with `hermes prompt-size` on Hermes 0.19.0, with no web search key set. This is sent with every call, although a cache makes repeats cheaper.

| Bot | Before | After | Change |
|---|---|---|---|
| planner | 80.8 KB | 52.2 KB | -35% |
| builder | 72.1 KB | 50.7 KB | -30% |
| checker | 78.3 KB | 56.8 KB | -28% |
| officer | 42.5 KB | 42.5 KB | +0% |

### Is a cheap builder first the right order?

Not shown yet. The one study we found compared both orders on 300 GitHub issues. A strong model first, with a weak one tidying up, matched the strong model alone at about 60% of its cost. A weak model first was best only on a small budget [30]. That study switched models when a patch was not valid. Here the switch comes when the proof, the checks or the checker reject the work, which is a better signal, but nobody has measured it.

So `--fast` stays off unless you ask for it. If you turn it on, compare tokens per pull request in `swarm score` with and without it.

## What to do next

In this order. The first two decide whether the rest is worth doing.

1. **Make 20 or more exam tasks** from your own merged work, and run them. Anthropic suggests starting with 20 to 50 tasks drawn from real failures [13]. The small edits to the bots' instructions made here have not been through an exam either.
2. **Watch `swarm score` for two weeks.** Look first at work that never became a pull request, then at the costliest items.
3. **Stop runaway runs.** In one study accuracy rose by 4.4 points from the cheapest run of a task to the next, and not after that. The costliest runs repeated more file views and edits [27]. Once `swarm score` shows your normal cost, set [`stop_at`](configuration.md#stop-a-runaway-run), which ends such a run. Three times the normal is our guess, not a finding. The builder's limit is 200 turns for every item, however small.
4. **Try the bots in a container.** Bots run as you and can read your files. This is the largest open risk. A project can now run [its proofs and checks](configuration.md#run-proofs-and-checks-in-a-container) and [its bots](configuration.md#let-the-bots-work-in-the-container) in one. Both are off until you set them. No real model has worked in it yet, and the planner, the officer, exams and everything with a browser stay outside.
5. **Let the checker open the app everywhere.** For Next.js, Vite, Astro and SvelteKit it now can. Other apps still need `frontend` settings.
6. **Test the tests more deeply on risky paths.** Taking the change out shows that a test notices the change, not that it notices every mistake. [`faults`](configuration.md#small-faults-in-changed-lines) puts small faults into the changed lines and tells the checker which ones nothing noticed. It is off until you set it, and nobody has measured yet what it finds.

## Looked at and left out

- **A generated map of the repo on every card.** Overviews in context files did not help agents, and context files raised cost by over 20% [31]. A smaller study found the opposite for run time and output tokens [32], so this is not settled. The planner now names the files that matter for that one item instead.
- **More checkers.** The strongest of eight review agents found only about a third of known defects [33], so more of the same check buys little. Checks in code come first. The optional [swarm-reviewer](bots.md#swarm-reviewer) is not a copy of the checker: it is told less, and it can use another model. Whether that finds more is not measured, so it is off by default.
- **More builders at once.** See "When not to use a swarm" in [research.md](research.md).
- **Changing when Hermes compresses a session.** `threshold: 0.65` in the bots' config does nothing for models under a 512K window, because Hermes raises it to 0.75. It is harmless, so it stays until an exam shows a better value.

Hermes behaviour was read from the published `hermes-agent` 0.19.0 package, and the parts used here were run against it. Two things were only read: how a bot's program is started, which is how `wake.py` knows that it still runs, and how the output of a scheduled script is sent.
