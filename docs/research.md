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
| On risky paths, small faults go into changed lines only, with one on each line, and are shown to the checker | Google mutates only changed code during code review and limits the faults for each line. It leaves out those that are likely to be irrelevant | [36] [37] |
| Dependency alerts name flaws being exploited now | OSV matches exact package versions, and CISA lists what attackers are using | [11] [12] |

## Where this project departs from its sources

- **Merging without a person.** With `"review": false`, a builder reads issue text, sees private code and changes main. That is all three properties in [9], which calls for supervision or another reliable check in that case. Limiting who can write requests, the scan, the checker and your CI reduce the risk. They do not remove it. This is why `review` is on by default.
- **Cost limit.** The rule in [7] compares pass counts only. This project also rejects a change that raises cost per solved task by more than 20%. That number is our choice, not a finding.
- **A merge queue.** Cursor removed a central integrator because every change from hundreds of workers had to pass through it. It also found that demanding a perfect state at every commit slowed the whole system [14]. This project keeps a strict queue per repo, because it runs a handful of builders and main may deploy. Expect it to become the bottleneck if you scale up.
- **Path checks in exams.** The advice in [13] is to grade the result, not the steps. This project follows it, except that touching something off limits fails the run.
- **Our own numbers.** Two attempts, five failures before a pause, a queue of eight, 12 notes per card and 60 exam runs a week are starting points. Change them when your results say so.

## Frontend work

These sources shaped the [frontend](frontend.md) skills and check.

- **The target is WCAG 2.2 level AA.** It is the current W3C recommendation. Conformance is judged on full pages, on every version of a page for different screen sizes, and on whole processes such as a checkout [17].
- **Failing it is normal.** In 2026 WebAIM found detectable failures on 95.9% of the top million home pages. The most common were low contrast, missing alternative text and missing form labels. Pages using ARIA had more errors on average than pages without it, although that does not show ARIA caused them [18]. So the skill puts native elements first. The W3C's own pattern guide says no ARIA is better than bad ARIA [19].
- **Tools are not enough.** W3C says evaluation tools can help but cannot decide whether a site is accessible [20]. A tool maker's study of its own audits put automatic detection at 57% of issues by count [21]. The rest is why the checker tests by hand and why the docs do not promise compliance.
- **The speed limits are the "good" thresholds for Core Web Vitals:** main content in 2.5 s, response in 200 ms and layout shift of 0.1, for three quarters of visits. Response time cannot be measured without a real user, so the check uses blocking time instead, as the source suggests [22]. The 300 KB script limit is our own starting point.
- **Generic design is a known habit of models.** Anthropic describes models drifting to the most common choices, such as Inter and purple gradients, when nobody gives direction, and reports better results from a short skill [23]. That is a vendor's account, not a controlled test. The written brief is our answer to the same problem.
- **The slow phone needs a processor to itself.** Chrome slows a tab down by interrupting its main thread every 200 microseconds and making it wait in a busy loop [35]. So a slowed tab keeps a processor busy even when the page does nothing. What that does on a busy computer was [measured for this project](frontend.md#what-the-browser-check-rejects). It is why the tests run fewer checks at once than the computer has processors.

## When not to use a swarm

A study of more than 1,100 runs found that teams of eight usually finished about six times sooner than one agent on the same token budget, but scored about 7% lower at 8 million tokens. Teams of 16 and 32 did no better than eight in the setup where they were tried. With a larger budget, one agent restarted in fresh sessions scored 97.0%, ahead of the best teams at 93.2% [5].

An earlier study of 180 agent setups points the same way. Every multi-agent design it tested did 39% to 70% worse on step-by-step reasoning tasks, while work that splits cleanly gained [15].

So parallel builders buy time, not quality. If your work is one long chain, set `max_builders` to 1. You still get the fresh sessions, checks and separate checker.

Harness parts also go stale. Each one assumes something the model cannot do alone, and in one long-running app build the evaluator paid for itself only on tasks beyond what the model could reliably do by itself [3]. Use the [exams](exams.md) to find out which parts still help you.

## Related work

Harbor [16] is a more general way to package and run agent tasks, usually in containers. This project has its own small runner because it grades the installed Hermes bots on the same cards they get in real work. For other agents, [`swarm exam harbor`](exams.md#use-the-tasks-with-harbor) writes tasks of kind `build` in Harbor's format, as the source of Harbor 0.32.0 reads it [38].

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
17. [Web Content Accessibility Guidelines (WCAG) 2.2](https://www.w3.org/TR/WCAG22/), W3C Recommendation, 12 December 2024.
18. [The WebAIM Million](https://webaim.org/projects/million/), WebAIM, 2026 report.
19. [Read Me First](https://www.w3.org/WAI/ARIA/apg/practices/read-me-first/), ARIA Authoring Practices Guide, W3C.
20. [Selecting Web Accessibility Evaluation Tools](https://www.w3.org/WAI/test-evaluate/tools/selecting/), W3C Web Accessibility Initiative.
21. [Automated Testing Study Identifies 57 Percent of Digital Accessibility Issues](https://www.deque.com/blog/automated-testing-study-identifies-57-percent-of-digital-accessibility-issues), Deque, 10 March 2021.
22. [Web Vitals](https://web.dev/articles/vitals), web.dev, Google.
23. [Improving frontend design through Skills](https://claude.com/blog/improving-frontend-design-through-skills), Anthropic, 12 November 2025.
24. Xiaonan Xu and Wenjing Wu, [Validation Evidence in LLM Repair Agents](https://arxiv.org/abs/2607.28871), arXiv:2607.28871, July 2026.
25. Ramtin Ehsani et al., [Where Do AI Coding Agents Fail?](https://arxiv.org/abs/2601.15195), arXiv:2601.15195, January 2026.
26. Parker Whitfill, Cheryl Wu, Joel Becker and Nate Rush, [Many SWE-bench-Passing PRs Would Not Be Merged into Main](https://metr.org/notes/2026-03-10-many-swe-bench-passing-prs-would-not-be-merged-into-main/), METR, 10 March 2026.
27. Longju Bai et al., [How Do AI Agents Spend Your Money?](https://arxiv.org/abs/2604.22750), arXiv:2604.22750, April 2026.
28. Ziqian Zhong, Aditi Raghunathan and Nicholas Carlini, [ImpossibleBench](https://arxiv.org/abs/2510.20270), arXiv:2510.20270, October 2025.
29. [Quantifying infrastructure noise in agentic coding evals](https://www.anthropic.com/engineering/infrastructure-noise), Anthropic.
30. Shubham Gandhi et al., [An Empirical Study on Strong-Weak Model Collaboration for Repo-level Code Generation](https://arxiv.org/abs/2505.20182), arXiv:2505.20182, May 2025.
31. Thibaud Gloaguen et al., [Evaluating AGENTS.md](https://arxiv.org/abs/2602.11988), arXiv:2602.11988, February 2026.
32. Jai Lal Lulla et al., [On the Impact of AGENTS.md Files on the Efficiency of AI Coding Agents](https://arxiv.org/abs/2601.20404), arXiv:2601.20404, January 2026.
33. Kristen Pereira et al., [CR-Bench-v2](https://arxiv.org/abs/2611.02566), arXiv:2611.02566, November 2026.
34. lozn00, [The job was not started because recent account payments have failed or your spending limit needs to be increased](https://github.com/orgs/community/discussions/165506), GitHub Community discussion 165506, 9 July 2025. A second report of the same words is [discussion 166876](https://github.com/orgs/community/discussions/166876), 20 July 2025.
35. [thread_cpu_throttler.cc](https://github.com/chromium/chromium/blob/main/third_party/blink/renderer/platform/scheduler/common/thread_cpu_throttler.cc), the Chromium source, read on 29 December 2026. A second thread interrupts the slowed thread every 200 microseconds, and the slowed thread then waits in a busy loop.
36. Goran Petrović, Marko Ivanković, Gordon Fraser and René Just, [Practical Mutation Testing at Scale](https://arxiv.org/abs/2102.11378), arXiv:2102.11378v2, 26 February 2021. Only the abstract was read.
37. Goran Petrović, Marko Ivanković, Gordon Fraser and René Just, [Does mutation testing improve testing practices?](https://arxiv.org/abs/2103.07189), arXiv:2103.07189v1, 12 March 2021. Only the abstract was read.
38. [harbor 0.32.0](https://pypi.org/project/harbor/0.32.0/), the Harbor package on PyPI. The task format and what its usage data holds were read from its source.
39. [Run Claude Code programmatically](https://code.claude.com/docs/en/headless), Claude Code documentation, read on 1 January 2027.
40. [CLI reference](https://code.claude.com/docs/en/cli-reference), Claude Code documentation, read on 1 January 2027. Permission modes: [Configure permissions](https://code.claude.com/docs/en/permissions).
41. [Authentication](https://code.claude.com/docs/en/authentication), Claude Code documentation, read on 1 January 2027.
42. [Set up Bash sandboxing](https://code.claude.com/docs/en/sandbox-setup), [the overview](https://code.claude.com/docs/en/sandboxing) and [troubleshooting](https://code.claude.com/docs/en/sandbox-troubleshooting), Claude Code documentation, read on 1 January 2027.
43. [Legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), Claude Code documentation, read on 1 January 2027.
44. [All settings](https://code.claude.com/docs/en/settings-reference) (`disableClaudeAiConnectors`) and [Environment variables](https://code.claude.com/docs/en/env-vars) (`ENABLE_CLAUDEAI_MCP_SERVERS`), Claude Code documentation, read on 1 January 2027.
45. The source of Codex CLI 0.180.0, read on 1 January 2027: where the login is kept ([storage.rs](https://raw.githubusercontent.com/openai/codex/rust-v0.180.0/codex-rs/login/src/auth/storage.rs), [storage_file.rs](https://raw.githubusercontent.com/openai/codex/rust-v0.180.0/codex-rs/login/src/auth/storage_file.rs)), how it is renewed ([manager.rs](https://raw.githubusercontent.com/openai/codex/rust-v0.180.0/codex-rs/login/src/auth/manager.rs)) and the words of its errors ([error.rs](https://raw.githubusercontent.com/openai/codex/rust-v0.180.0/codex-rs/protocol/src/error.rs)). The keys of a permission profile were read in [permissions_toml.rs](https://raw.githubusercontent.com/openai/codex/main/codex-rs/config/src/permissions_toml.rs), on the main branch. What its sandbox does was measured, not read.
