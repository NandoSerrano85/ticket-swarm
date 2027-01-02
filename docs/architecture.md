# Architecture

One scheduler, written in plain Python, runs every two minutes, and within seconds [when something finishes](#when-something-finishes). It reads state, moves each item one step and exits. Bots never talk to each other. They read a card, do one thing and finish.

## Life of a request

| Step | Who | What must be true to go on |
|---|---|---|
| Intake | `intake.py` | The request is new or changed, and comes from a trusted author or your own folder |
| Plan | planner | Each item has a goal, a proof command, a narrow area, known blockers and a size of S or M |
| Prepare | `steps.py` | The project's `setup` command worked in a fresh checkout |
| Build | builder | The change is committed, inside its area, with no tests deleted and no protected file touched |
| Verify | `steps.py`, `security.py` | The scan is clean, the proof passes, the proof fails with the change taken out, and the project's checks pass. If the project [asks for it](configuration.md#small-faults-in-changed-lines), small faults are tried too, and the checker hears which ones nothing noticed. For screens, the browser check too |
| Review, if `code_review` is on | swarm-reviewer | A pass verdict from a bot that saw only the request, the rules and the diff |
| Check | checker | A pass verdict that answers every security note. Risky changes need two. The verdict at the start counts, also in bold. Without one there, a fail outweighs a pass |
| Publish | `steps.py` | Main is merged in, the proof passes again and the repo's own pre-push hook passes. Where a bot with a sandbox has worked, the swarm runs [your own gate](configuration.md#your-push-gate) by itself, without tokens, and then pushes with no hook. With `"gate": true` in [`container`](configuration.md#your-gate-in-the-container) it does so for every push, and the gate runs in the container |
| Review of the pull request, if `pr_review` is on | swarm-reviewer | It read the open pull request in depth. Code wrote what it found there as a comment that starts with `/swarm`, and a builder fixed it on the same pull request. With `"pr_review": 2` a new reviewer then reads it again |
| Merge | you, or `steps.py` | CI is green, no review is required, and main has not moved since the last test |

**How a verdict is read.** `VERDICT: PASS` needs the colon and `PASS` in capitals. Bold is fine, as in `**VERDICT:** PASS`. A fail also counts in small letters or without the colon. Anything else is no verdict, and the check is tried again later. So doubt never lets work through.

## When something goes wrong

| Problem | Response |
|---|---|
| Proof, check or review fails | Back to the builder once, with the reason |
| A builder's run costs many times the normal, and the project [set a limit](configuration.md#stop-a-runaway-run) | It is stopped. Work that it had committed in full is tested. Else that is a failed attempt |
| Second failure, or the bot asks a question | The planner makes one different plan |
| That fails too | The item is set aside and other work goes on |
| A project check fails on main too | The builder is not blamed. A fix for main is planned, and the item is then checked again with no bot. `setup` runs again first, because main may need other packages now |
| A check fails once and passes on a second run | It counts as a pass and the checker is told |
| CI fails, main conflicts or you ask for a change on an open pull request | Fixed on the same pull request, up to three rounds |
| GitHub did not run a check because of billing | No builder is called and you are told. [The pull request waits](configuration.md#checks-that-github-did-not-run), and with `"review": false` it merges once the checks have run and passed |
| A crash, a missing verdict or no answer from GitHub | Retried after 30 minutes, then 1, 2 and 4 hours. In a round of fixes on an open pull request the round starts again and does not count |
| A step dies and its process number goes to another program | Code compares when that program started with when the step did. In doubt the step still runs |
| A plan waits for an item that no request asked for, or that was given up | The plan goes back to the planner. If an item is given up later, the daily summary and `swarm status` name what waits for it |
| The computer cannot be measured | Work under way goes on. Nothing new starts, and you are told once |
| Docker is off and a proof, check or push needs it | The item keeps its place and costs no attempt. That project starts nothing new, other projects go on, and it continues by itself when Docker runs. Code asks Docker, so printing the message is not enough. This also holds for a browser check of your own that starts Docker |
| A [container](configuration.md#run-proofs-and-checks-in-a-container) is needed and its image is missing, or its setting is wrong | The item keeps its place and costs no attempt. That project starts nothing new, you are told once, and it goes on by itself when all is there. A command or a bot never runs outside instead |
| A container does not start, or its `setup` also fails without the change | You are told, and it is tried again like a crash. No attempt is lost |
| A bot cannot log in | A quiet 3 minute pause, because one failure is often a glitch. After a second one you are told, and it tries again every 15 minutes |
| Usage limit | One pause for everything, from 30 minutes up to 4 hours. Hermes 0.19.0 and older cannot pause a board, so there the waiting cards are held one by one and come back when the pause ends |
| Five items fail in a row | That project pauses for a day |
| GitHub requires a person's review | The project pauses and you are told. The rule is never overridden |
| Harness, rules or exams changed on disk | Everything stops until you run `swarm resume` |

## Bots that do not run on Hermes

Hermes has a task board. Claude Code and Codex CLI have none, so `runners.py` keeps a card of its own for each such run, in `cards/`, with the same states and outcomes. The scheduler reads both kinds the same way, and one project can use both.

- The scheduler only writes a card. At the end of each pass it starts the waiting ones, unless a pause is on.
- Each run is watched by a small program of its own. It saves what the bot uses, keeps the time limit, and ends what the bot started, also what put itself in the background. Without the sandbox, a program that has a clean environment, no parent and another folder is not found. The watcher also stops a bot a few seconds after its answer, and one whose card was put away.
- A card that cannot be read or saved is reported once, and the others go on. A bot whose card cannot be read is stopped, so that no second one starts beside it. A card whose folder is gone parks its item, and the retry makes the folder again. The state is saved before any bot starts.
- What differs between the two programs is in one class for each, `Claude` in `runners.py` and `Codex` in `codex.py`.
- A bot on Codex CLI [cannot write the git folder](configuration.md#what-a-bot-on-codex-cli-can-do). So code commits what it left, after it has ended and before its card says `done`. Nothing it left is trusted: code looks for repositories in the folder before the first git command, and runs no hook. What it adds is scanned for secrets before it is committed. A commit that fails through nobody's fault is noted, and tried again by code before the work is checked. Until then nothing else merges in that folder.
- A commit by Claude Code needs the repo's git folder to be open, so `main`, what was fetched from the remote and the `HEAD` and index of your checkout are [closed to the bot's commands](configuration.md#what-a-bot-on-claude-code-can-do) again.
- A card is run at most twice. A run lost to a usage limit, a failed login or a shutdown does not count.
- Before each step that uses an item's folder after a sandboxed bot, the swarm looks for a git repository inside it with commands that run nothing, and takes out its `.git`.
- The folder of an item's screenshots is emptied before code uses it, and a card's temporary folder is made new, without following a link. A link in place of an item's folder is taken away. A folder whose `.git` is not what git made there is not used.

## When work ends

Every card is a new session, and so is every retry of one. A second attempt, a check, a plan or an audit knows only its card and the files, never what an earlier bot was thinking.

After a regular pass, `cleanup.py` puts things back. It needs no command and no setting. "At once" means after the next regular pass, so within about two minutes. A bot is also stopped after an [extra pass](#when-something-finishes).

| What | When it goes |
|---|---|
| A bot still working on an item that is parked or over | At once |
| Servers and other processes left running in the item's folder | Before each check, and when the folder goes |
| Anything a proof, check, build or `setup` command started | When that command ends or runs out of time |
| A project's [container](configuration.md#run-proofs-and-checks-in-a-container) and its copy of the folder | When its command ends. If the step was killed, before the next one, or when the folder goes |
| Folders that the container keeps for an item | When the item is over |
| The container of a [bot that works in one](configuration.md#let-the-bots-work-in-the-container) | When its card ends. If it was killed, before the next step |
| The git folder and the settings of such a bot, in `.worktrees/swarm-<item>.bot` | Made new for each bot, and gone when the item is over |
| The worktree of an item that was merged, set aside, replaced or dropped | At once |
| The worktree of a parked item | After three days, or three days after its next retry was due. A later try goes on from its branch |
| The branch, here and on GitHub | At once when merged, if nobody has added to it |
| The branch of work that was not merged | After 14 days, and only here. A parked item's branch stays |
| The item's cards | Archived on the board when its folder goes |
| Its logs, card texts and screenshots | 14 days after its folder |
| The security officer's checkout | When no audit is running |
| Hermes's old card logs and events | After 30 days |
| Hermes's old sessions | After 30 days, for bots installed from now on |

An open pull request keeps its worktree, because fixes need it. Files that were never committed are saved first, as `jobs/<project>-<item>-unfinished.patch`. If they cannot be saved, the folder stays and you are told.

It never touches your own worktrees, a branch it did not make, a branch with newer commits, or a process that still has a parent or a terminal. A program that puts itself in the background, such as Docker or a database started by `pg_ctl`, is only stopped if it runs from the item's folder.

## Files

| File | Job |
|---|---|
| `swarm.py` | State, scheduler and the command line |
| `intake.py` | Issues, notes and ticket files become checked plans |
| `steps.py` | Verify, publish and merge, each in its own process |
| `frontend.py`, `ui-check.mjs` | Browser check of changed screens |
| `security.py` | Pattern scan of every change |
| `officer.py` | Security news, dependency checks and audits |
| `memory.py` | Notes each project keeps. A repeated note is stored once, with a count |
| `corrections.py` | A [repeated correction](self-improvement.md#corrections-that-keep-coming-up) is offered to you as a note |
| `gone.py` | A note that [names a file which is gone](self-improvement.md#notes-that-name-a-file-which-is-gone) stays off the cards |
| `review.py` | The optional [code review](bots.md#swarm-reviewer): what its card says and how its verdict is read |
| `lessons.py` | [Problems that bots report](self-improvement.md#problems-that-bots-report), cleaned and grouped for the owner |
| `exam.py` | Lays out, runs and grades exams |
| `harbor.py` | Writes exam tasks [for Harbor](exams.md#use-the-tasks-with-harbor) |
| `improve.py` | The [self-improvement loop](self-improvement.md): when it runs, what it decides, and the watch afterwards. Off by default |
| `trial.py` | Which change the loop may make, and trying it on a copy of the bot |
| `cleanup.py` | Puts things back when work ends |
| `budget.py` | Knows what a normal run costs, and when one is [stopped](configuration.md#stop-a-runaway-run) |
| `runners.py` | Lets bots run on [Claude Code or Codex CLI](configuration.md#bots-on-claude-code-or-codex-cli): their cards, their processes and what they use |
| `codex.py` | What is Codex CLI's own: its command, its sandbox, what its output means, and the commit by code |
| `container.py` | Runs a project's proofs and checks [in a container](configuration.md#run-proofs-and-checks-in-a-container), if it names an image, and its [push gate](configuration.md#your-gate-in-the-container) if asked |
| `inside.py` | Lets bots [work in that container](configuration.md#let-the-bots-work-in-the-container). Hermes calls it in place of `docker`, and before each tool call. It also brings the builder's commits over |
| `faults.py` | Puts [small faults](configuration.md#small-faults-in-changed-lines) into changed lines, to see if a test notices them |
| `wake.py` | Notices finished work [between two regular passes](#when-something-finishes) |
| `reports.py` | Status, the live scoreboard, costs and scans |
| `upgrade.py` | Installs a newer version and goes back |
| `measure.sh` | Free processor, memory and disk |
| `staged/profiles/` | The four bots' instructions |
| `skills/frontend/`, `skills/frontend-review/` | How to build and how to check screens |
| `skills/work-items/` | How to write a good work item |

## State

Everything lives in `~/.hermes/swarm`, and only the scheduler writes `state.json`. Deleting it forgets which requests were handled, so keep it.

How many bots run at once is the lowest of: free cores less two, free memory less 4 GB at 2 GB per bot, a learned ceiling, and each project's `max_builders`. The ceiling starts at 2, rises by one after every three finished items and stops at 4. A first usage limit halves it but leaves at least 2, a second one in a row can leave 1, and a busy machine lowers it by one. `swarm parallel <n>` sets both the ceiling and where it stops, up to 12.

Projects share the slots. The one with the least running goes first, then the one that has waited longest. Nothing new starts with less than 10 GB of free disk, less than 6 GB of free memory or fewer than 3 processors. You are told in the chat: at once about the disk, and about the other two when work has waited for an hour while nothing runs, then once a day.

`swarm status` says why nothing new starts, with a line that begins "New work is on hold". Above the projects it names what holds up all of them:

- an exam is running;
- the computer cannot be measured, or it has too little free disk, too little free memory or too few processors for one bot.

Under a project it names what holds up that one:

- a pause: a day after five failed items in a row or for a review that GitHub requires, an hour when planning could not start;
- Docker was off at the last check and an item needs it;
- the code reviewer is wanted and not installed;
- [`max_open_prs` or `max_builders`](configuration.md) is reached, or is not a number.

The scheduler asks the same functions, so both follow the same rules. The report measures the computer when you ask, for at most 5 seconds. The scheduler takes up to 120, so if those 5 are not enough the report says only that work *may* be on hold. An approved item says itself what it waits for: an item that must be merged first, or one that holds the same files. An item that holds files, but whose file is gone, broken or has no proper `area`, holds all files of its repo until you correct it or the swarm gives it up. If it says nothing and nothing is on hold, it waits for a free place. A usage limit, a failed login and a scheduler that is off are on the first lines, as before.

## When something finishes

A regular pass that leaves work running also starts a small watcher. Every 5 seconds it looks whether a bot's run or a step of the scheduler has ended since the last pass, also by a crash or a usage limit. If so, it runs the scheduler once more, and the next step starts.

- **It decides nothing.** Every rule, limit and lock stays in the scheduler. It is the same pass, only earlier.
- **It lets a bot close down first.** A card ends a moment before the bot's own program does. The watcher waits for the program, for at most 30 seconds. If something else has ended meanwhile, the extra pass leaves the item of such a builder, checker or reviewer alone, because its folder is used next. What the planner and the officer have to say is complete when their card ends, so that is taken. A regular pass does not look at this, as before.
- **Messages still come every two minutes.** Hermes sends only what a regular pass prints, so what an extra pass has to say is kept for the next regular one. If an extra pass still runs then, the regular one waits for it, for at most a minute. After that it gives up, and its messages, the count of the load and the new watcher come two minutes later.
- **Extra passes do not count the load.** Two busy regular passes in a row lower the number of bots, as before. Extra ones follow each other within seconds and would say nothing new.
- **Nothing depends on it.** The next regular pass replaces it, so it never runs an old version for long. If it dies, or the regular passes stop, it is as if it were not there. If it stops with an error, you are told, at most once a day, and the reason is in `jobs/watch.log.1`. If the computer kills it, for example because memory runs out, you hear nothing, and the next regular pass starts another.

It looks at the board and at the scheduler's own files, so it needs no hook in Hermes and no change to the bots' settings. Three waits are not shortened. Where code merges on GitHub, it reads GitHub's checks no sooner than two and a half minutes after the publish step, because some are listed late. That is as long as it ever took before, and a minute more than the average. Hermes itself looks for new cards once a minute unless you change that, and an open pull request is looked at every 10 minutes. How Hermes behaves was read in its [0.19.0 package](gaps.md#looked-at-and-left-out).

**Measured** with the real scheduler and one small item, from the first pass to merged. Hermes and the bots were fakes that finished after a set time, and the checks were trivial:

| Each of the two bots takes | Only regular passes | With the watcher |
|---|---|---|
| 20 seconds | 600 seconds | 66 seconds |
| 60 seconds | 600 seconds | 146 seconds |
| 100 seconds | 600 seconds | 226 seconds |

Each is one run. The scheduler's own steps took seconds here, so nearly all of each two minutes was waiting. Real steps take longer and end at any moment, so expect less. A wait for the next pass is one minute on average. Without GitHub an item has five of them, so about 5 minutes less. Where you merge, it is about 3 until you hear that it is ready. Where code merges on GitHub it is about 3 too: four waits less, and one minute more before the merge. These averages are calculated. Nobody has measured it in a real project yet.

Why it is built this way: [research.md](research.md).
