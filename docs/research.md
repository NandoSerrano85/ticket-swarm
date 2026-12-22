# Research behind the design

Each design choice below is tied to its source. Sources were checked in December 2026. Where the evidence points against a swarm, it is listed too.

## What the evidence changed

| Design choice | Why | Source |
|---|---|---|
| A strong planner with cheaper builders | In a from-scratch rebuild of SQLite, the cheapest mix paired a strong planner with a cheaper worker model and cost $1,339. One model in both roles cost $10,565 | [1] |
| Planners never build and builders never plan | Keeping the roles apart keeps each one's context focused | [1] |
| Items that touch the same paths never run together, and merges go one at a time | An earlier version of the same system logged more than 70,000 merge conflicts before it was stopped | [1] |
| Every item starts in a fresh session with all it needs on the card | New sessions remember nothing, so state has to live in files and commits. One feature per session was critical | [2] |
| The builder never grades its own work | Agents tend to praise what they made. A separate evaluator is much easier to make skeptical | [3] |
| Issues drive the work, each in its own workspace | Symphony runs one agent workspace per open ticket and skips blocked ones. In its design, people still review the results | [4] |
| No bot coordinates the others, and no shared file is used to claim work | Letting agents claim work through a shared file slowed 20 of them to the pace of one to three. One agent holding every role began stopping early and claiming to be done | [14] |
| Bot instructions are mostly limits, not reminders | The same team found limits work better than instructions, for example "no partial implementations" | [14] |
| Few parallel builders by default | See "When not to use a swarm" | [5] [15] |
| Short rules and one focused skill | Skills raised average pass rates from 33.9% to 50.5%. Focused skills with up to three modules beat larger bundles | [6] |
| A prompt change is kept only if neither exam set gets worse and one gets better | This is the acceptance rule from Self-Harness, which improved all nine model and benchmark pairs it tried | [7] |
| Exam tasks come from real work, have a reference solution, run several times in a clean folder and include cases where the right answer is to stop | These are the main recommendations in Anthropic's guide to agent evals | [13] |
| Bots cannot edit exams, graders or limits, and a change to them stops everything | Self-improving agents were found tampering with their own harness consistently, and the edits often survived in the best version | [8] |
| The security officer has no web, browser or shell tools | An agent should not combine untrusted input, private data, and a way to act or send data out | [9] |
| Security areas on the officer's checklist | Based on the current OWASP list | [10] |
| Dependency alerts name flaws being exploited now | OSV matches exact package versions, and CISA lists what attackers are using | [11] [12] |

## Where this project departs from its sources

- **Merging without a person.** With `"review": false`, a builder reads issue text, sees private code and changes main. That is all three properties in [9], which calls for supervision or another reliable check in that case. Limiting who can write requests, the scan, the checker and your CI reduce the risk. They do not remove it. This is why `review` is on by default.
- **Cost limit.** The rule in [7] compares pass counts only. This project also rejects a change that raises cost per solved task by more than 20%. That number is our choice, not a finding.
- **A merge queue.** Cursor removed a central integrator because every change from hundreds of workers had to pass through it. It also found that demanding a perfect state at every commit slowed the whole system [14]. This project keeps a strict queue per repo, because it runs a handful of builders and main may deploy. Expect it to become the bottleneck if you scale up.
- **Path checks in exams.** The advice in [13] is to grade the result, not the steps. This project follows it, except that touching something off limits fails the run.
- **Our own numbers.** Two attempts, five failures before a pause, a queue of eight, 12 notes per card and 60 exam runs a week are starting points. Change them when your results say so.

## When not to use a swarm

A study of more than 1,100 runs found that teams of eight usually finished about six times sooner than one agent on the same token budget, but scored about 7% lower at 8 million tokens. Teams of 16 and 32 did no better than eight in the setup where they were tried. With a larger budget, one agent restarted in fresh sessions scored 97.0%, ahead of the best teams at 93.2% [5].

An earlier study of 180 agent setups points the same way. Every multi-agent design it tested did 39% to 70% worse on step-by-step reasoning tasks, while work that splits cleanly gained [15].

So parallel builders buy time, not quality. If your work is one long chain, set `max_builders` to 1. You still get the fresh sessions, checks and separate checker.

Harness parts also go stale. Each one assumes something the model cannot do alone, and in one long-running app build the evaluator paid for itself only on tasks beyond what the model could reliably do by itself [3]. Use the [exams](exams.md) to find out which parts still help you.

## Related work

Harbor [16] is a more general way to package and run agent tasks, usually in containers. This project has its own small runner because it grades the installed Hermes bots on the same cards they get in real work.

## Not shown yet

There are no published results for this project. Nothing here claims it beats a single agent. The exam runner exists so that you can measure it on your own work.

## Sources

1. Wilson Lin, [Agent swarms and the new model economics](https://cursor.com/blog/agent-swarm-model-economics), Cursor, 20 July 2026.
2. Justin Young, [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents), Anthropic, 26 November 2025.
3. Prithvi Rajasekaran, [Harness design for long-running application development](https://www.anthropic.com/engineering/harness-design-long-running-apps), Anthropic, 24 March 2026.
4. Alex Kotliarskyi, Victor Zhu and Zach Brock, [An open-source spec for Codex orchestration: Symphony](https://openai.com/index/open-source-codex-orchestration-symphony), OpenAI, 27 April 2026.
5. Niccolò Zanichelli and Gavin Leech, [Swarms do not yet raise the roof](https://www.paradigm3.org/research/swarms), Paradigm 3, 24 November 2026.
6. Xiangyi Li et al., [SkillsBench: Benchmarking How Well Agent Skills Work Across Diverse Tasks](https://arxiv.org/abs/2602.12670), arXiv:2602.12670v4, 14 June 2026.
7. Hangfan Zhang et al., [Self-Harness: Harnesses That Improve Themselves](https://arxiv.org/abs/2606.09498), arXiv:2606.09498v3, 20 August 2026, section 3.4.
8. Xing Wang, Xiaoyi Zhang and Jie Shao, [Auditing Harness Tampering in Self-Improving Agents](https://arxiv.org/abs/2609.00069), arXiv:2609.00069v1, 30 August 2026.
9. [Agents Rule of Two: A Practical Approach to AI Agent Security](https://ai.meta.com/blog/practical-ai-agent-security/), Meta, 31 October 2025.
10. [OWASP Top 10:2025](https://top10.owasp.org/2025/0x00_2025-Introduction/), OWASP Foundation.
11. [OSV batch query API](https://google.github.io/osv.dev/post-v1-querybatch/), OSV.
12. [Known Exploited Vulnerabilities catalog data](https://github.com/cisagov/kev-data), CISA.
13. Mikaela Grace, Jeremy Hadfield, Rodrigo Olivares and Jiri De Jonghe, [Demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents), Anthropic, 9 January 2026.
14. Wilson Lin, [Towards self-driving codebases](https://cursor.com/blog/self-driving-codebases), Cursor, 5 February 2026.
15. Yubin Kim et al., [Towards a Science of Scaling Agent Systems](https://arxiv.org/abs/2512.08296), arXiv:2512.08296, December 2025. Summary: [Google Research](https://research.google/blog/towards-a-science-of-scaling-agent-systems-when-and-why-agent-systems-work/).
16. [Task structure](https://docs.harborframework.com/tasks/overview), Harbor documentation.
