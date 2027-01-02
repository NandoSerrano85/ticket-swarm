# Roadmap

What exists, what comes next, and how we will know each piece is done.

## Built

- Scheduler, area locks, a merge queue per repo, and recovery from failures
- Work from GitHub issues, folders, ticket files with dependencies, and plain notes
- Projects with several repos
- Security scan on every change, weekly audits, and daily dependency checks
- Notes per project
- Browser check and skills for frontend work, used whenever an item changes a screen
- Exam runner with fairness checks, cheat detection and resume
- A public demo exam: a sample app and ten tasks. No real bot has a score on it yet
- A checker's exam: 20 changes with one planted fault and 20 good ones. No real bot has a score on it yet
- A planner's exam: 12 batches of requests. No real bot has a score on it yet
- A check that each proof fails when the change is taken out
- Fixes for failed CI, conflicts and `/swarm` comments on an open pull request
- A live scoreboard per project and bot version
- A [self-improvement loop](self-improvement.md), off by default. No real project has used it yet
- Problems that bots report, grouped into one request a week for the owner
- Cost by item and bot, and a strong builder for second attempts
- Worktrees, branches, cards and leftover processes cleaned up when work ends
- Works with Hermes 0.19.0, which cannot read a card from a file or pause a board
- The builder and the checker are told what the terminal blocks, and what to do instead
- The next step starts within seconds of the last one, and not at the next two-minute round
- A builder's run that costs many times the normal is stopped, if a project [asks for it](configuration.md#stop-a-runaway-run). No real project has used it yet
- On risky paths, [small faults](configuration.md#small-faults-in-changed-lines) in the changed lines test the tests, if a project asks for it. No real project has used it yet
- Install, upgrade and undo
- The builder, the checker and the reviewer can [run on Claude Code or Codex CLI](configuration.md#bots-on-claude-code-or-codex-cli), if a project asks for it. No real model has run through either yet

It has automated tests with fake bots. **It has no published record on real tickets yet.** Getting one comes first.

## Next

### 1. A record on real work
Run it on a small public repo with `review` on.

- [ ] 10 real issues finished, with pull requests anyone can read
- [ ] Results published: passed first time, set aside, hours, tokens
- [ ] Every problem found is an issue in this repo

### 2. A public demo exam
A small sample repo with fair tasks, so that anyone can try the exams without private code. The tasks are built ([how to run them](exams.md#try-it-with-the-demo)). The first score needs real bots, so it is still open.

- [x] 10 build tasks, including two where stopping is right
- [x] `swarm exam check` passes for all of them
- [ ] A first score from three runs per task, with the bot version and model

### 3. The three-setup comparison
The one described in [evals.md](evals.md#first-comparison-to-run).

- [ ] All three setups run the same ten tasks, three times each
- [ ] The result is published, even if one agent wins
- [ ] The README recommends whichever setup the result supports

### 4. Exams for the checker, planner and officer
Tasks and targets are in [evals.md](evals.md#an-exam-for-each-bot). The checker's is built ([how to run it](exams.md#test-the-checker)). So are the planner's ([how to run it](exams.md#test-the-planner)) and the officer's ([how to run it](exams.md#test-the-officer)). None has a published score yet.

For the checker:

- [x] A test proves that every planted fault is real
- [x] Every good change passes its own tests
- [x] Graders match file and line range in code, with no model
- [ ] First scores published beside the targets

For the planner:

- [x] A test proves that the right plan passes each task, and that wrong plans fail
- [x] Graders in code, with no model
- [ ] First scores published beside the targets

For the officer:

- [x] A test proves that every planted flaw can be used, and that the sound apps withstand all ten attacks
- [x] Graders in code, with no model
- [ ] First scores published beside the targets

### 5. Frontend exam
Does the [frontend](frontend.md) work make better screens? Same tasks with and without the skills.

- [x] Six screen tasks with planted traps: a dialog that loses focus, a table on a phone, an error nobody hears, a heavy chart, very long names, and a new screen with only a brief. They are [built](exams.md#test-the-screens), and `swarm exam run demo-frontend --plain` runs them without the skill. No bot of this swarm has run them yet. In a trial, fresh agents on a strong model passed all six with and without it. On a smaller model they passed 6 of 6 with it and 2 of 6 without, one run each, which is a first sign and not a result
- [x] The checker is scored on faults the browser check cannot see: 24 finished changes to the same six screens, 12 with a fault that the browser check lets through and 12 good. They are [built](exams.md#test-the-checker-on-screens), and `--plain` runs them with no frontend part on the card and no `frontend-review` skill. Every one is proven in a real browser. Fresh agents outside the swarm tried them. On a strong model they found all 12 faults with the frontend part of the card and without it. On a smaller model they found 11 of 12 with it and 8 of 12 without, one run each, which is a first sign and not a result. The tries also found defects in good changes, now put right. No bot of this swarm has sat them yet
- [x] A run that takes away the skill alone and leaves the rest of the card. `--plain` takes the whole frontend part away, so it cannot tell the skill from the screenshots and the brief. `swarm exam run <project> --no-skill` is [built](exams.md#test-the-screens), for the builder and the checker. Both runs use the same copy of the bot, so they can also be set against each other. No bot of this swarm has run either yet
- [ ] People who do not know which is which compare the screens for the design question
- [ ] Results published, even if the skills make no difference

### 6. Live scoreboard
Built. How each number is counted is in [evals.md](evals.md#the-live-scoreboard). It has no real numbers yet.

`swarm score` for the last 7 and 28 days, per project and bot version.

- [x] Shows merged, passed first time, replanned, set aside, faults that reached main, median hours, runs lost to usage limits, and times the owner was interrupted
- [x] Every rate shows its count, and says "too few to tell" under ten items
- [x] Reads run records only and uses no AI

### 7. Self-improvement
Built, and off by default. How it works is in [self-improvement.md](self-improvement.md). Tests with fake bots show the four points below. It has not run with real bots, so nobody knows yet whether it helps. A project needs its own fair exam before it is switched on.

- [x] A harmful change is rejected
- [x] A change that helps `practice` but hurts `held_out` is rejected
- [x] An attempt to edit a grader is blocked and reported
- [x] A good change is kept, and a later drop rolls it back

### 8. Problems that bots report
Built. Three different items with the same problem become one written request for the owner. No real bot has reported one yet. How it works is in [self-improvement.md](self-improvement.md#problems-that-bots-report).

- [x] Three similar lines from three items make one request. Two do not, and three from one item do not
- [x] A line that asks to weaken a check is dropped
- [x] A project's path or name and a fake key never reach the file or the request
- [x] No second request within a week
- [x] A repeated note is stored once, with its count
- [x] No project's notes or rules change
- [x] `lessons.py` is in `seal()`
- [x] Connected: cards invite the line, dropped lines are in the daily summary, and `swarm score` shows the top five

### 9. Code review with fresh eyes
Built, and off by default. A separate bot reads each change and is told nothing about how it was made ([how](bots.md#swarm-reviewer)). It has no real numbers yet.

- [x] Its card has nothing that another bot or a test said
- [x] A pass takes no other check away, and a fail costs an attempt
- [x] A project that asks for it never gets work through without it
- [x] An exam with planted faults compares the checker alone with the checker and the reviewer
- [x] Good changes that it rejects are counted in the same exam
- [x] It can read the open pull request in depth. What it finds is a comment there, and a builder fixes it on the same pull request
- [x] It can do so two or three times, each time in a new session, so that the first answer is read with fresh eyes too
- [x] Where code merges, nothing merges before that review, and a pull request it could not read is left to the owner
- [ ] First scores published

### 10. Better notes in a project's memory
Built, and off by default. Nobody has measured whether it helps. How it works is in [self-improvement.md](self-improvement.md#better-notes-in-a-projects-memory).

- [x] The same correction for three requests makes one suggestion, and nothing reaches a card until the owner accepts it
- [x] Only trusted authors' comments are kept
- [x] A note whose files are gone is left off the cards, marked and never deleted
- [ ] Tried with real bots

## Later

The reasons for some of these are in [gaps.md](gaps.md).

- **Isolation.** Bots run as you, unless a project asks for a container.
  - [x] [Proofs and checks can run in a container](configuration.md#run-proofs-and-checks-in-a-container)
  - [x] [The builder, the checker and the reviewer can work in one](configuration.md#let-the-bots-work-in-the-container)
  - [x] [Your push gate can run in one](configuration.md#your-gate-in-the-container), if you set `gate`. Tried with a real Docker on Linux and a small `Makefile`, not on a real project
  - [ ] The browser check, `dependency_check` and the project's `setup`, and the other git hooks
  - [ ] Tried with real bots, and on a Mac
  - [ ] The planner, the officer, exams, and the checker of screens
- **Other runners.** Hermes Agent is needed, and four bots can run on another program.
  - [x] [Claude Code](configuration.md#bots-on-claude-code-or-codex-cli) for the builder, the senior, the checker and the reviewer
  - [ ] Tried with real models, and on a Mac
  - [x] [Codex CLI](configuration.md#bots-on-claude-code-or-codex-cli) for the same four bots. Code commits their work
  - [ ] Codex CLI by hand on a Mac. Its tests passed there by a job on GitHub, against a pretend model
  - [ ] Stop a run on Codex CLI for its cost, which needs usage while it works
  - [ ] Close a single file on Linux also after it is replaced
  - [ ] Open more to a bot in the sandbox, such as a server on this computer or a cache folder, without switching the sandbox off
  - [x] Bots with a sandbox in a repo whose git hooks lie in it, such as husky's, with [your own push gate](configuration.md#your-push-gate), which a bot cannot choose. It can still change files that the gate reads, such as a `Makefile`. The tests use a pretend husky. husky 9.1.7 and 8.0.3 themselves were tried once by hand, on Linux
  - [ ] Run the proof, the checks and the push gate of a bot with a sandbox in a sandbox too. A [container](configuration.md#your-gate-in-the-container) does this if you ask for one. Without it what they run is free of the sandbox
  - [ ] Exams and self-improvement for bots on another program
- **Harbor tasks.** Harbor also gives a task its own folder with instructions, tests and a solution [16].
  - [x] [`swarm exam harbor` writes build tasks for Harbor](exams.md#use-the-tasks-with-harbor). Harbor's own oracle and nop pass and fail the demo tasks as they should
  - [ ] Run with another agent
  - [ ] The other kinds of task

## Not planned

- Bots that talk to each other. They work through cards and code.
- A bot that manages other bots. The scheduler stays plain code.
- Merging past a required review.

Sources: [research.md](research.md#sources).
