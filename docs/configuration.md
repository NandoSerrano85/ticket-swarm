# Configuration

Each project lives in `~/.hermes/swarm/projects/<name>/`. After changing a file there, run `swarm resume` again: the harness stops when its settings change without you.

| File | Purpose |
|---|---|
| `harness.json` | repo, checks, limits and where work comes from |
| `rules.md` | what bots must know about this project, under 8,000 characters |
| `inbox/` | drop a `.md` file here to ask for something |
| `memory.md` | what the bots have learned; change it with `swarm remember` and `swarm forget`. A note that [names a file which is gone](self-improvement.md#notes-that-name-a-file-which-is-gone) is marked there |
| `corrections.json` | the `RULE:` lines of checkers and reviewers and what you asked to have fixed, not protected against a bot's changes. What [keeps coming up](self-improvement.md#corrections-that-keep-coming-up) is offered to you as a note |

## harness.json

| Setting | Meaning |
|---|---|
| `repo`, `main` | path to the clone and its main branch |
| `setup` | command that makes a fresh checkout ready, such as `pnpm install --frozen-lockfile`. It runs once before a builder starts, and must leave no files git does not ignore. A server it starts with `&` is stopped when it ends |
| `checks` | commands that must exit 0 on every change |
| `protected` | paths no bot may change |
| `risky` | paths that always get a second check |
| `faults` | such as `5`: on `risky` paths, code puts [small faults](#small-faults-in-changed-lines) into the changed lines and looks if a test notices them. `true` means 10, and 50 is the most. Off if not set, and also if it is not a whole number |
| `container` | a Docker image, such as `my-app:dev`: the proof and the checks [run in a container](#run-proofs-and-checks-in-a-container) and not as you. The bots [can too](#let-the-bots-work-in-the-container). Off if not set |
| `also_allowed` | paths any item may change, such as a lock file |
| `dependency_check` | audit command, run when dependencies change |
| `auto` | plan and start work without asking |
| `review` | `true`: a person merges. `false`: code merges |
| `code_review` | `true`: a separate bot [reads every change with fresh eyes](#code-review-with-fresh-eyes) before the checker. Off if not set |
| `pr_review` | `true`: the same bot [reads each open pull request in depth](#a-review-of-the-open-pull-request), and a builder fixes what it finds there. `2`: when that is answered, a new reviewer reads it once more. `3` is the most, and a higher number counts as 3. Off if not set |
| `runners` | which bots run on [Claude Code or Codex CLI](#bots-on-claude-code-or-codex-cli) and not on Hermes. Off if not set |
| `stop_at` | such as `3`: a builder's run is [stopped](#stop-a-runaway-run) once it has cost three times as much as a normal one. `true` means 3, and the least is 2. Off if not set, and also if it is not a number |
| `merge` | `squash`, `merge` or `rebase` |
| `ignore_unpaid_checks` | `true`: with `"review": false`, the swarm merges although GitHub [did not run a check because of billing](#checks-that-github-did-not-run). Off if not set |
| `ci_grace` | With `"review": false`: seconds between two looks when GitHub does not say why a check failed. The first look is five times this after the publish step, but no more than two minutes longer than this, because GitHub lists some checks late. 30 if not set, so 150 seconds |
| `max_builders` | most items at once for this project (4 if not set). If this is not a number, nothing new starts there, and you are told. With 0 or less nothing starts either, and a fraction counts as the next whole number. `swarm parallel <n>` sets the most for all projects together |
| `max_open_prs` | while this many of its pull requests are waiting, the project starts nothing new (5 if not set). One that is being fixed or merged does not count. If this is not a number, nothing new starts either. 0 or less and fractions work as in `max_builders`. You are told when it happens, and `swarm status` says so for as long as it lasts |
| `local` | `true` for a repo with a plain git remote and no GitHub. It is merged automatically |
| `security_audit` | weekly audit by the officer |
| `lessons` | `false`: this project's bots are not asked [what slowed them down](self-improvement.md#problems-that-bots-report), and nothing they say about it is kept. On if not set |
| `suggest_notes` | `true`: checkers and reviewers are asked for a `RULE:` line, their lines and what you ask to have fixed are kept, and a [correction that keeps coming up](self-improvement.md#corrections-that-keep-coming-up) is offered to you as a note. Off if not set |
| `check_notes` | `true`: a note that [names a file which is gone](self-improvement.md#notes-that-name-a-file-which-is-gone) is marked, and left off the cards where it is clear. Off if not set |
| `frontend` | rarely needed. Changes to screens are recognised and checked without it. It overrides how, and `false` turns that off. See [Frontend work](frontend.md) |

## Where work comes from

```json
"sources": [
  {"type": "github", "repo": "you/my-app", "authors": ["you"], "me": "you"},
  {"type": "folder", "path": "~/notes/my-app", "glob": "*.md"},
  {"type": "tickets", "path": "~/tickets", "glob": "*/*.md", "skip_lanes": ["OWNER"]}
]
```

- **github:** open issues written by `authors`. With `me`, issues assigned only to someone else are skipped.
- **folder:** every matching file is one request.
- **tickets:** files with frontmatter `id, repo, lane, priority, phase, depends_on, status`. Only tickets whose dependencies are done are offered. Files are never changed. `swarm tickets <project>` shows what is ready and what blocks the rest.

## Code review with fresh eyes

The [swarm-reviewer](bots.md#swarm-reviewer) reads every change of a project that asks for it. To switch it on:

1. In your clone of this repo, run `git pull` and then `python3 install.py --add-reviewer`. `swarm upgrade` does not change the files in the clone. It uses the checker's model. Add `--strong <model>` for another one from the same provider.
2. Run `hermes gateway restart`.
3. Put `"code_review": true` in the project's `harness.json`, and run `swarm resume`.

Without step 1, the project starts no new work and you are told once. Work that was under way keeps its place and waits. A change is never passed without the review you asked for.

It costs one more bot run for every attempt. `swarm score` shows how many items it read, how many it sent back, and its share of the tokens. Fewer items may pass first time, because there is one more way to fail. Read what it sent back for the first few items: if it is often wrong, switch it off. With `"review": true`, its verdict is on the pull request too. [An exam](exams.md#test-the-code-reviewer) shows what it adds to the checker.

### A review of the open pull request

With `"pr_review": true` the reviewer reads a pull request once more, in depth, after the swarm has opened it. It needs the same bot, so do steps 1 and 2 above first. You can set it with `code_review`, or without it.

- **What it reads.** The request, the project's rules and the whole change, with the code around it. It is told nothing that was written on the pull request, and nothing another bot said.
- **What it finds is a comment on the pull request.** Code writes it, and it starts with `/swarm`. Code also gives it to a builder, so it does not matter whose GitHub account the swarm uses. The builder fixes it on the same pull request. The checker gets the same list and what the builder says about it, and is told to fail the fix if a point is neither fixed nor shown to be wrong. This uses one of the three rounds below.
- **A pass is a comment too.** It does not start with `/swarm`, so it starts no work.
- **Small issues are marked `small`.** With a pass they are only in the comment. With a fail the builder gets them too, but it may leave them, and the checker is told not to fail the fix for them. A list of more than 20,000 characters is cut, and says so.
- **With `"pr_review": 2` there are two reviews.** When the first is answered, a new bot reads the whole pull request again, with the fixes in it. It is not told that there was a first one. The second comes also when the first found nothing. `true` means one. Each comment names the commit that was read, and with more than one review also which one it is. `swarm status` shows when one is still to come. After new code in a new attempt they count from one again. You hear that the pull request is ready only after the last.
- **After the last review, a round of fixes is not read again.** The checker checks it, also for a change without risk. That holds for the reviewer's own findings, for a red check and for your `/swarm` comments. The checker sees what the round has to answer. But when a merge is refused after a pass and a builder writes new code in a new attempt, the pull request is read again, as often as you set.
- **With `"review": true` you merge,** whatever it says. You are told when the pull request is ready for you.
- **With `"review": false` code merges,** as it does without this setting, but only after the last review. After a pass, or once the fix has passed the checker, the pull request goes through the merge queue: GitHub's checks must be green, and a review that the repo requires still stops it. After a pass the swarm looks at the pull request once more first. If you closed it or wrote a `/swarm` comment while it was read, that is done first.
- **When something goes wrong, the pull request is left to you,** and you are told once. Code does not merge it after that. This happens when a reviewer gives no verdict five times in a row, when it asks for help, when a round of fixes fails before or after the review, when no round of fixes is left for what it found, when part of what must be fixed is outside the files that the item may change, when a fail does not say what is wrong, when the builder changes nothing because it thinks that every point is wrong, when someone pushes to the branch, and when the worktree holds anything other than the commit that was pushed. If the bot is not installed, the pull request waits.
- **A conflict, a red check or your own `/swarm` comment is not lost.** Before the pull request is read, those are dealt with first. After it, a red check or your comment goes to the builder together with what the reviewer found, in one round. If the checker fails that round, the second attempt gets all of it again. A conflict with main is always merged first. If you push to the branch yourself, it is yours: it is not read, and code does not merge it.
- With no round of fixes left, the findings are still written on the pull request. That comment does not start with `/swarm`, because no builder will act on it.
- Switch the setting off, and a pull request that still waited for its review goes on as it did before. If you lower the number, it goes on once it has had that many. A higher number does not bring back a pull request whose last review is already answered.
- **All reviews share the three rounds of fixes** with red checks and your own comments. With two or three reviews they are used up sooner, and then it is left to you.

Each review costs one more bot run for each pull request, and a round of fixes when it finds something. `swarm score` counts it with the other code reviews. It has been tested with fake bots only. Nobody has measured what it finds.

## Pull requests that wait for you

Every 10 minutes the swarm looks at its open pull requests, and does this by itself:

- **CI fails:** the builder gets the failing part of the log and pushes a fix to the same pull request.
- **It conflicts with main:** code merges main in. A builder is called only if that fails.
- **You want a change:** start a comment or review with `/swarm`, for example `/swarm use the other date format`. A review that requests changes works too. Your line comments go with it. Only people in `authors` are listened to, or the repo's owner if there is no GitHub source.

After three rounds, or once anyone else pushes to the branch, it is left to you. What you write while a fix is being made is read after it. The pull request's text is brought up to date with each fix. If you edit that text yourself, the swarm never touches it again, so it then no longer shows the newest verdicts.

### Checks that GitHub did not run

When payments on your GitHub account have failed, or its spending limit is reached, GitHub starts no job. Each check then reads as failed, with a note that begins "The job was not started because recent account payments have failed or your spending limit needs to be increased" [34]. No change to the code can fix that.

- **No builder is called for it,** and it uses up none of the three rounds. You are told once a day for each project, with the names of the checks, however many of its pull requests wait.
- **Everything else goes on.** Your `/swarm` comments, conflicts with main and checks that really fail are handled as before. A real failure next to an unpaid check is still fixed.
- **Only a job that never started counts.** A note on the job must begin with GitHub's own sentence, and the job must have no step. A job that ran can write any note, so its word is not taken. GitHub's words further on in a note do not count either, because such a note may quote a workflow file.
- **When GitHub does not answer, nobody is called yet.** The swarm asks again at its next two looks, ten minutes apart. If GitHub still does not say why the check failed, it is a failure like any other and a builder gets it, as before. So a token that may not read checks delays a fix by twenty minutes and stops none.
- **The swarm does not merge past such a check.** With `"review": false` the pull request stays open and waits. No builder gets a second attempt for it, and it does not count as a failed item. Once the checks have run and passed, it takes its turn in the merge queue again, with no bot. If a round of fixes failed while it waited, or someone pushed to it, it is left to you and code does not merge it. Other items of the project go on and wait the same way, until `max_open_prs` pull requests are open.
- If you want it to merge all the same, set `"ignore_unpaid_checks": true`. The item's own proof and the project's checks have still passed on your computer. A check that really fails still stops the merge, and so does one that GitHub would not explain. A check your repo requires is still enforced by GitHub.
- A failed check from another service, such as a secret scanner, is a real failure. Only jobs of the pull request's own repo are asked about.

This was tested with a fake `gh` only. Nobody has run it against a real job that GitHub did not start. To see what GitHub says about one of yours, take the number at the end of the failed job's address:

```bash
gh api repos/OWNER/REPO/check-runs/JOB/annotations
```

```bash
gh api repos/OWNER/REPO/actions/jobs/JOB --jq .steps
```

The first must show the note, and the second must print `[]`.

## Tokens

`swarm score` starts with the [live scoreboard](evals.md#the-live-scoreboard). Below it, it shows what items cost, by bot, how much came from the cache, and how much went on work that never became a pull request. It shows what [a normal run](#stop-a-runaway-run) costs. It ends with the [problems that bots report](self-improvement.md#problems-that-bots-report) most often. Counts are weighted by price: output 5, cache writes 1.25, cache reads 0.1.

### Small faults in changed lines

The swarm always takes a change out and runs the proof again. That shows that a test notices the change, and not that it notices a mistake in it. With `"faults": 5` and at least one path in `risky`, code goes further. After all other checks have passed, it puts up to five small faults into the changed lines, one at a time. After each it runs the proof, and then the project's checks if the proof did not notice. The checker's card gets the numbers, and file, line, old and new code of each fault that the proof did not notice. Nothing is rejected by code for them.

- **What is a fault:** `<` becomes `<=`, `==` becomes `!=`, `and` becomes `or`, a `not` goes, `True` becomes `False`, `+` becomes `-`, or a call on a line of its own is left out. There is at most one on each line, and they are spread over the change.
- **Where:** only in new or changed lines of `risky` paths, and never in tests, in lines that start with a call to a logger or to print, or in types and text between tags as far as code can tell. It knows Python, JavaScript, TypeScript, Go, Java, Kotlin, C#, Rust, C and C++. It leaves strings and comments alone. For all but Python it finds them with patterns and not with a parser, so it can be wrong. A file where it sees that it cannot tell them from code is passed over, and the checker is told which.
- **It happens in a copy.** That is a second worktree with all that git ignores, such as installed packages and `.env` files. It is removed afterwards. Links and text files among those, such as a virtual environment, can hold the full path of the bot's folder. In the copy that path is changed. Nothing locks the bot's folder, though: a command that finds it some other way, such as in a file that is not text, could still write there.
- **Not in every project:** submodules are empty in the copy. If the proof needs them, no fault is tried, and the checker is told why.
- **The faulty code really runs, as you,** or [in the container](#run-proofs-and-checks-in-a-container) if the project has one. A missing `not` can run what the change was careful not to run. So switch this on only where the tests use test data, and nothing that they can reach is real.
- **A missed fault is not always a missing test.** Some change nothing that anyone can see. The checker is asked to look hardest at these lines, and to fail the change for one only if access, money or data would be at risk.
- **If no fault in a file was noticed,** the whole file is broken once. If nothing fails then either, no test loads it, or the tests run code from another folder. The card says so.
- **A fault that only a project check noticed is counted apart,** and is on the card with the name of that check. A check that runs no tests, such as one for format or types, can fail for reasons that have nothing to do with the rule that broke.
- **A fault counts as noticed if a command fails for any reason,** also if the faulty code does not compile. If a command takes more than three times as long as in the copy without a fault, that is counted apart too. At the end the good code runs once more. If it no longer passes, the numbers are not counted, and the checker is told.
- **It takes time and space:** one run of the proof and the checks in the copy, then at least one run of the proof for each fault. No command is started after ten minutes, and one that still runs is ended. What is left is the removal of the copy. A copy is only made if 10 GB of disk stay free, counted as if it shared no space. If something goes wrong, the work goes on, and the checker is told that not all faults were tried.

The builder is told on its card where this applies. `swarm score` shows how many faults were tried, how many the proof noticed, and how many only a project check.

Google does this in its code reviews, also only for changed code and with a limit for each line ([source 36](research.md#sources)). Its researchers report that developers who used it wrote more tests ([source 37](research.md#sources)). Nobody has measured what it does for bots.

### Run proofs and checks in a container

A proof runs code that a bot wrote. Without this it runs as you, and can read your files. With `container`, the swarm runs the proof, the project's `checks` and [small faults](#small-faults-in-changed-lines) in a Docker container.

```json
"container": {
  "image": "my-app:dev",
  "setup": "npm ci --ignore-scripts",
  "own": ["node_modules"]
}
```

For Python that could be `"setup": "python -m venv .venv && .venv/bin/pip install -r requirements.txt"` with `"own": [".venv"]`, and proofs that call `.venv/bin/python`.

| Setting | Meaning |
|---|---|
| `image` | must already be on your computer. The swarm never pulls one. It needs `sh`, and all that your proofs and checks call. `"container": "my-app:dev"` is short for only this. A tag can point to another image later. `my-app@sha256:...` cannot |
| `setup` | a command that runs in the container before the proof, and again after a merge with main. It may use the network |
| `own` | folders in the checkout that the container keeps for itself, such as installed packages. Git must not track files in them. On a Mac the bots need packages for macOS, and the container needs those for Linux. `setup` needs at least one, because nothing else that it writes is kept |
| `network` | `true`: proofs and checks may use the network too. Then they can also send out what they can read |
| `memory` | the most memory for one container, such as `4g`. No limit if not set |
| `bots` | `true`: [the bots work in it too](#let-the-bots-work-in-the-container). Off if not set |
| `gate` | `true` or `false`. `true`: [your push gate runs in it too](#your-push-gate). Off if not set |

- **Every command gets a new copy** of the item's folder, and the copy goes away when the command ends. So nothing that a command writes is used outside, and a command also does not find what an earlier one wrote. If a check needs a build, put both in one command. Only the folders in `own` stay, until `setup` runs again or the item is over.
- **What it can see:** that copy, with all that git ignores, such as `.env` files. And git's own folder of the repo, read-only, with a password in the address of a remote if there is one. Your other files are not there. Neither are your environment variables: write `CI=1 npm test` if a command needs one. There is one exception: if Docker's own settings name a proxy, Docker passes that on to `setup`, and with `"network": true` to the others too.
- **What it can do:** it runs with your user number, without extra rights, with at most 4096 processes, and without a network.
- **What does not work in it:** a proof that needs `docker compose`, because it cannot start containers. A test that commits to the repo itself. Git in a clone that borrows its objects from another one. Scripts that use `git diff-index` or `git diff-files` see changes where there are none, but `git status` and `git diff` are right. Your user number has no name in most images, so `whoami` and some database tools can fail.
- **`setup` can send out what it can read,** because it has a network. Many package managers run scripts that the packages, or the change itself, bring along. Switch that off where you can, as `--ignore-scripts` does.
- **`setup` always starts with empty folders** in `own`. That is a full install each time, but a package that the change no longer asks for is really gone.
- **It never falls back** to running outside. What happens depends on what is wrong, and none of it counts as a failed attempt:
  - **The setting is wrong, the image is missing, Docker is off, or you may not use it:** the work keeps its place, the project starts nothing new, and you are told once. It goes on by itself when all is there again. After a change in `harness.json` run `swarm resume`.
  - **The container cannot start or cannot write into its folders, or Docker went off three times during the same step:** you are told, and an `auto` project tries again up to four times within some hours. After that the item is set aside. Finished work is tested and checked again then, but not built again. Only in a round of fixes on an open pull request, and after `swarm retry`, a builder starts again.
- **If `setup` fails,** it runs again without the change. If it fails there too, nobody is blamed, and the item is tried again later. If it passes there, the change goes back to the builder.
- **If a command is killed,** it runs once more. If that happens again, it counts as failed. The builder is told if the memory ran out.
- **The planner, the builder and the checker are told** on their cards which image it is, and what is not there.
- **It takes time and space:** each command waits for its copy. Large folders that git ignores are copied too. Name them in `own` if the container does not need them, and also if you cannot read them, such as the data of a database. The container then gets an empty folder there. 2 GB of disk have to stay free.
- **Not for every Docker:** if Docker runs without root, or maps users in some other way, a container cannot write into the copy. Each step tries that first, and stops if it does not work.
- **Not in the container:** the bots, unless you set `bots`. The project's own `setup`, the browser check with its build and server, `dependency_check`, the repo's git hooks, and exams. With `gate` the `pre-push` hook [runs in the container](#your-push-gate) too. So this alone is not a sandbox: a bot can still run its code as you while it builds.

It was tried with a real Docker on Linux: small Python programs, a virtual environment, and `npm ci` with one package from a file. Nobody has used it on a real project or on a Mac yet.

### Let the bots work in the container

With `"bots": true` in `container`, the builder, the senior, the checker and the code reviewer work in a container with the same image. Their commands run there, and so do the tools with which they read, search and write files. Without it a bot can read every file that you can.

```json
"container": {
  "image": "my-app:dev",
  "setup": "npm ci --ignore-scripts",
  "own": ["node_modules"],
  "bots": true
}
```

The image needs `bash` and `git` for this. The limits are the same as for a proof: no extra rights, no network, and `memory` if you set it. `setup` runs before the first bot starts, and the folders in `own` are then there for the bots too. With `"network": true` the bots reach the internet, and also services on your own network. There is no limit on the disk space that a bot can fill.

- **What a bot sees:** the item's folder itself and not a copy. A git folder of its own. The history of the repo, read-only, with every branch and commit that is in your clone. Its card, the project's rules and the request, read-only. Nothing else of your computer.
- **Only commits of the builder come over.** Its git folder is used only inside a container. When the builder is done, a container without the bot writes the new commits into one file, and git outside checks each object in it. If a commit holds a submodule or a `.gitattributes` with a filter, the good commits before it are kept, and the next bot is told. This is also done for a builder that gives up or is stopped. If they cannot be read because the disk is full or something ended the container, they stay where they are and it is tried again, three times in all. A commit by the checker or the reviewer is ignored. Changes that they leave in the folder are seen by the next step, as before.
- **Commits that are not on the item's branch,** on another branch or in `git stash`, come over as well. The next card names them. No branch of yours holds them, so git may clean them up later. A builder that ends in the middle of a rebase has failed, and the next one is told where the rest is. The bot's reflog is gone.
- **The bot's git has no remote,** and the repo's commit hooks do not run. Your name, your e-mail address and your ignore file hold there too. Your other git settings do not, so the commits are not signed.
- **Which tools a bot has:** the terminal, the file tools, its to-do list, reading skills, and its own card. Code refuses all others. Above all it cannot make a new card, because that could start a bot outside. It cannot hand over files with its card either. Word, Excel, PDF and notebook files it has to read with a command, because Hermes opens some of these outside the container. A path with `..` is refused there for the same reason. Web search works only with `"network": true`.
- **The bots' instructions in the repo,** such as `AGENTS.md`, also in subfolders, are the ones on main. A change to them counts after the merge.
- **Each bot gets a second Hermes profile,** such as `builder-docker`. It is written again for every card from the bot's own profile, so change only that one. A profile with hooks of its own cannot be used. `install.py --uninstall` moves the second ones aside too.
- **If Docker is off, the image is gone or the `container` setting has a mistake,** work waits, as above. You are told, also while the project is paused. None of these bots starts outside instead. The one exception is the checker of a change with screens, which always works outside.
- **It does not work in a repo** with submodules, with git LFS or another filter, or in a clone that borrows its objects from another one, leaves some out, or has a sparse checkout. The project then starts nothing, and you are told why.

**What still runs outside, as you:**

- The planner and the security officer. They read the code and are told not to run it.
- The checker, for a change with screens, because it opens them in a browser.
- The project's `setup`, the browser check with its build and server, `dependency_check`, the repo's git hooks for pushes and merges (with `"gate": true` the one for pushes [runs in the container](#your-push-gate)), and exams. Some of these run code that a bot wrote. If you use one of them, a bot can still get out that way.
- Git, on the files that a bot left. If your own git settings name a filter or a diff program, a bot can write a `.gitattributes` that makes git run it on a file of its choice. Git LFS is such a filter.
- What a bot writes on its card. If you have a chat follow a card, Hermes can send it files whose paths stand in the bot's summary.
- Hermes itself. It holds your model keys and sends the model what the bot reads. A container shares the kernel with your computer, so a fault in Docker or in Linux is a way out too.
- The check of each tool call is a small program. If it cannot run or has no answer after five minutes, Hermes 0.19.0 lets the call through. So before each card the swarm runs it once, and starts no bot unless it refuses.

It was tried on Linux with a real Docker, Hermes 0.19.0 and a pretend model that followed a script: an item from the builder to the finished branch, and attempts to read a private file directly and through links, to change the repo's objects, and to make a card for a bot outside. All of those attempts failed. GitHub runs some of them again for each change, with a real Docker and Hermes 0.19.0 but no model. **No real model has worked in it yet,** and nobody has tried it on a Mac. Whether bots do worse work in there is not measured.

### Stop a runaway run

Some runs go round in circles and cost many times the normal, and still fail. With `"stop_at": 3` in a project's `harness.json`, code stops a builder's run once it has cost three times as much as a normal one.

- **What is normal** is the median of the last 30 runs of the same kind: the same repo, builder, model and item size, `S` or `M`. With fewer than 10 such runs nothing is stopped. So after a change of model nothing is stopped for a while.
- **Only a bot's first run on an item counts for it.** Later runs, rounds of fixes on an open pull request, and what is left after a usage limit or a crash are left out, because they are often smaller. They can still be stopped. After a usage limit or a crash only the new start is measured.
- **Runs are written down in every project,** also without the setting, in `projects/<name>/costs.jsonl`: each one that committed something or was stopped. `swarm score` shows what is normal and at what cost a run is stopped. Look there first.
- **If a stopped run had committed all it did,** that is tested and checked like any other work. Else it is a failed attempt: the next builder is told why, and finds the work in the folder. After the second attempt the item goes back to the planner. In a round of fixes on an open pull request nothing changes either: two attempts, then it is left to you. The daily summary names each run that was stopped.
- **The next bot starts only when the old one has really ended,** because both use the same folder. If a run cannot be stopped within ten minutes, you are told once, and the swarm goes on trying. Removing the setting ends that, unless the card has been put away already.
- **Runs that were stopped count for what is normal too.** If the work itself gets larger, runs are stopped at first, and then the normal goes up. With 30 runs on record that can take 15 stopped runs or more, and five failed items in a row pause a project. Then raise the number or remove the setting for a while.
- **Only builders are stopped.** A checker or reviewer that costs too much still ends after its time limit.
- The swarm looks in every pass, so at least every two minutes, and a run can go a little over. This needs a Hermes that writes the tokens down while a bot works. 0.19.0 does so after each call to the model, but with the Codex app server only at the end of a turn. As long as they cannot be read, nothing is stopped.

Three is a guess and not a finding. In [one study](gaps.md#what-to-do-next) more cost did not bring more accuracy after a point, but nobody has measured this limit here. It was tested with fake bots only. A limit that is too low also stops runs that would have worked.

**A cheap builder with a strong backup:** install with `--strong <model> --fast <model>`, and second attempts go to the strong model. For an older install, set the builder's model in `~/.hermes/profiles/builder/config.yaml` to the cheap one, then run `python3 install.py --add-senior`, with `--strong <model>` if it should differ from the planner's. If `swarm score` shows most items being handed over, the cheap model is too weak for your work and costs more than it saves.

Each bot is given only the tools it needs, in `platform_toolsets` in its `config.yaml`. `swarm upgrade` does not change that file, so for an older install copy the line for each bot from `TOOLS` in `install.py`. The upgrade names the bots whose list differs.

## Bots on Claude Code or Codex CLI

The builder, the senior builder, the checker and the code reviewer can run on Claude Code or on Codex CLI and not on Hermes. The swarm starts either one without a terminal: Claude Code in its [non-interactive mode](https://code.claude.com/docs/en/headless) [39] [40], Codex CLI as `codex exec`. It is off until you say so, and **no real model has run through either**. Both real programs passed their tests on macOS and Linux, by a job on GitHub, against a pretend model.

```json
"runners": {
  "builder": "codex",
  "senior": {"use": "claude", "model": "opus", "effort": "high"},
  "checker": {"use": "codex", "effort": "high"}
}
```

The names are `builder`, `senior`, `checker` and `swarm-reviewer`. A bot that is not named stays on Hermes. You can mix the programs. A value is `"hermes"`, `"claude"`, `"codex"`, or an object with `use` and any of these.

| Key | Meaning |
|---|---|
| `model` | as the program's `--model` takes it. Its own default if not set |
| `effort` | `low`, `medium`, `high`, `xhigh` or `max`. The model has to know the level |
| `api_key` | `true`: pay with your key, `ANTHROPIC_API_KEY` for Claude Code, `CODEX_API_KEY` or `OPENAI_API_KEY` for Codex CLI. Off if not set, so that a key in your environment does not take the place of your subscription [41] |
| `sandbox` | `false` switches the program's sandbox off. On if not set |
| `network` | Codex CLI only. `true` lets its commands use the network. Off if not set. Its commands can read most of your files, such as `~/.config/gh/hosts.yml` with your GitHub token, and with the network on they can send them away |

A senior without a model of its own runs like any other builder, so name a stronger one. The `senior` is used only if Hermes has a profile of that name, as before.

**You still need Hermes.** It runs the planner, the officer, exams and self-improvement, and the schedule. These bots take their instructions from their Hermes profile, and also whether they have the web. Claude Code takes the number of turns from there too. So exams and self-improvement test a bot on Hermes, not on the other programs.

### Set it up

1. Install the program.
   - Claude Code 2.1.358 or newer. On Linux install `bubblewrap` and `socat` too [42].
   - Codex CLI 0.180.0 or newer. Its package brings its own sandbox helper.

   These are the only versions that were tried. `SWARM_CLAUDE` or `SWARM_CODEX` can name another file to run.
2. Sign in.
   - `claude auth login`. The schedule may not reach your login, for example through the macOS Keychain. Then make a token with `claude setup-token` and set `CLAUDE_CODE_OAUTH_TOKEN` where the schedule runs [41].
   - `codex login`. The swarm needs the login to be in the file `auth.json` in `~/.codex`, or in `CODEX_HOME`. A login that is only in the system's keyring is not found [45]. If your `auth.json` holds an API key, it is used, and costs money, also without `api_key`.

   Neither has been tried from the schedule, and no real login has been used.
3. Add `runners` to `harness.json` and run `swarm resume <project>`.

`swarm status` says when a program is missing or too old, when `api_key` is true and no key is set, when Codex CLI has neither a key nor an `auth.json`, and when a repo cannot have a bot with a sandbox: one with [submodules, or hooks that cannot be used](#what-a-bot-on-claude-code-can-do). Cards then wait, and no attempt is lost. A key must be set where the schedule runs, not only in your shell. If the login fails, everything pauses and you are told.

`swarm upgrade --back` is refused while such a bot works, because the earlier version may not know of it. Where the earlier version does not know Codex CLI, it is also refused while an item waits for a bot on it, or while its folder holds a commit or a merge that the swarm still has to finish: let the item end, or drop it. A card of such a bot that still waits is unknown to a version from before `runners`, which parks its item. A normal upgrade can run at any time: a bot that works goes on with the code it started with.

On Ubuntu a system setting can stop either sandbox from starting. Claude Code's page on [sandbox problems](https://code.claude.com/docs/en/sandbox-troubleshooting) says how to allow it [42].

### How the two differ

| | Claude Code | Codex CLI |
|---|---|---|
| Who commits | the bot | the swarm, after the bot ends |
| Your `.git` | open for a commit, with some files closed | read-only for the bot's commands |
| Network of its commands | through a proxy | none, unless `network` is `true` |
| What is used, and a [runaway run](#stop-a-runaway-run) | counted while it works, so a run can be stopped half way | known only when a run finishes, so a run is **not** stopped for its cost, and one that fails or is stopped is not counted |
| Turns | limited | not limited. The card's time limit ends a run |
| Your own settings of the program | not loaded | not loaded, also not your own model provider or default model |
| `AGENTS.md` | the bot is told to read it | the same |

### What a bot on Claude Code can do

- It runs with `--permission-mode dontAsk`, so only the listed tools work. The checker and the reviewer have no tool for editing files, but their commands can still change and commit files, as on Hermes. None of these bots has a browser tool, also where the Hermes profile of the checker has one. `swarm ui` still checks screens.
- The settings files of you and of the repo are not loaded, so their hooks, rules and MCP servers do nothing. The bot is told to read the repo's `AGENTS.md` or `CLAUDE.md` itself.
- Its commands write only in the item's folder, in a temporary folder of the card alone (`$TMPDIR`, removed after the run) and in the git folder that a commit needs. The sandbox enforces this [42].
- In that git folder, its commands cannot write the hooks, the settings, `main`, what was last fetched from the remote, or the `HEAD` and the index of your own checkout. If `main` is only in `packed-refs`, the swarm first writes it out as a file of its own, with the same commit. So a `git fetch` by the bot fails if the remote has moved on. The swarm fetches by itself.
- So that no bot can make them, the swarm also makes `.git/commondir` with `./` in it, which points git at the folder it uses anyway, and empty `.git/info/attributes` and `info/exclude`, if they are not there. It removes them again once no bot with a sandbox works in the repo, if they still say what it wrote. After a crash the next pass does it. While `commondir` is there, `git rev-parse --git-common-dir` gives the full path also at the top of your checkout. A script that compares it with `--git-dir` then takes your checkout for a linked worktree.
- **Some of this lapses when you use git in your own checkout while a bot works.** git replaces a file when it writes it, and the sandbox closed only the old one. So after you pull or commit, that bot's commands could write `main`, and after a `git status` or `add` the index. A switch of branch does the same for `HEAD`. What was fetched from the remote stays closed.
- A repo with **submodules** gets no bot with a sandbox: a bot's command could change the settings of a submodule, and git runs programs that such settings name, outside the sandbox. Cards wait and you are told.
- A repo that keeps its **git hooks in its own files**, as husky does with `core.hooksPath`, can have a bot. The folder that the setting names has to be on `main` or in your checkout (husky: run `npm install` there). Where it is in neither, where it goes through `..`, `.git` or a link, is the whole repo or is spelled otherwise than on the disk, where it holds a link, or where a hook folder leads into the git folder (but for git's own `hooks`) or into the folder of an item, no bot with a sandbox works on the repo. Cards wait and you are told. Your [push gate](#your-push-gate) says which hook then runs.
- In such a repo, the swarm's own git commands in an item's folder run none of the hooks of that folder, which the bot could change. So your `commit-msg`, `post-checkout`, `post-merge` and other such hooks do not run for them, also not when the swarm merges `main` into the branch.
- git 2.54 and newer also takes hooks from its settings (`hook.<name>.command`). A repo gets no bot with a sandbox where such a command, for an event that a git command of the swarm sets off, names a relative path, a file of the repo, or a path in an item's folder or in the git folder (but for its `hooks`). `pre-commit` and `post-commit` are no such events. A command with a whole path outside stops nothing. This looks at the words of the command: one such as `make lint`, which reads a file of the folder without naming it, is not seen. As a `pre-push` hook it runs as part of your push gate, without tokens. For another event it runs as before, with your environment.
- A hook for another event than `pre-push` that the bot cannot change, such as a `post-checkout` in `.git/hooks`, still runs in the item's folder with your environment. If it reads a file of that folder and runs what the file names, as the tools that manage hooks do, it runs a bot's content with your tokens. That is so on Hermes too. Other programs which your own git settings name with a path inside the repo, such as a clean filter or a diff driver, are **not** protected.
- A bot can also make a git repository of its own inside its folder, with such settings. Before the swarm uses that folder again, it takes out that `.git`, and the attempt fails. git run by you in that folder, before the swarm has done so, is not protected.
- While a command of a bot runs, Claude Code keeps `.git/config.lock` in your repo. So your own `git config`, and any git command that writes a setting, fails with "could not lock config file" then. Try again later. Do not delete the file.
- **Other branches are not locked.** A bot can also write replacement refs and `.git/info/grafts`, which change what git shows of a commit. The swarm reads neither, and nor do the proof and the project's checks, so they get no change past a check. Your own git still reads them. If git's `shallow` file names a commit of the change, which would hide the work before it, the attempt fails. Bots on Hermes can write all of these.
- If you, or `git gc`, pack the refs while a bot works, its later commands cannot read `main`. It stays as it was. A repo that uses the `reftable` format cannot be locked this way. Nor can one where git does not say where its folder is. Cards there wait and you are told.
- Its commands **can read most files that you can read**, and **can reach any host** that speaks through Claude Code's proxy, such as a web server. Your Hermes keys, the exams, the state, the logins of Claude Code and of Codex CLI, and Claude Code's own folder, with your chats, are closed to it. What appears in a closed folder while it works is closed too. [A single file can open again](#a-closed-file-that-is-replaced). The one part it can read there is what Claude Code saves for its own item, such as a long output. A token or a key that goes along is hidden from its commands.
- **The proof and the project's checks run later without this sandbox**, as your user. So a test file that a bot wrote can do what its commands could not. To close that too, [run proofs and checks in a container](#run-proofs-and-checks-in-a-container).
- **Many projects need more than the sandbox allows.** This was seen on Linux. On macOS only one thing is known, from a test: a plain `mktemp` takes the system's temporary folder, which is refused, so a bot has to write `mktemp "$TMPDIR/x.XXXXXX"`.
  - Each command has a network of its own. A server started by one command cannot be reached by the next. Start it in the same command as what uses it.
  - A server on your computer's `127.0.0.1`, such as a test database, cannot be reached.
  - A plain TCP connection to another computer fails. Only programs that use the proxy get out.
  - Unix sockets are refused, so Docker and Python's `multiprocessing.Manager` fail.
  - Your home folder is read-only, also `~/.cache` and `~/.npm`, and so is `/tmp` apart from `$TMPDIR`.

  A bot then blocks or uses up its two attempts. There is no setting yet that opens more, short of `"sandbox": false`.
- A command left running in the background is switched off for a bot, and a bot that has given its answer is stopped a few seconds later.
- Claude Code's own documentation says that its sandbox is **not a security boundary** [42]. Treat it like the other bots: for anything sensitive, use a separate user or machine.
- With `"sandbox": false`, commands can write and read whatever you can, **and can move `main`**. Only the file tools stay in the folder.
- On Linux, git inside the sandbox shows files such as `.bashrc`, `.gitconfig` and `.mcp.json` as new. They are only there while a command runs, and the bot is told to leave them. An empty `.claude` folder can stay behind. In your `.git`, Claude Code also leaves `NOTES_MERGE_WORKTREE/`, `glab-cli/`, `lfs/`, `remotes/`, `config.worktree`, `objects/info/alternates`, `objects/info/commit-graphs/` and files named `.claude-sandbox-noreplace`.
- A bot may write in the folder of its item's screenshots. Before the swarm uses that folder, it empties it, so that a link which a bot left there leads nowhere.
- The connectors of your Claude account, such as mail, are switched off for a bot [44].

### Your push gate

Where a bot with a sandbox has worked in the folder of an item, your `pre-push` gate no longer runs as part of `git push`. The folder holds what the bot wrote, and a gate that runs `make lint` or `npm test` runs that. So the swarm runs the gate by itself, before the push, and then pushes with no hook. This holds for the push of the branch and, with `local`, for the push to `main`. With `"gate": true` in `container` it holds for every push of the project, also where no such bot worked, and the gate [runs in the container](#your-gate-in-the-container).

**Without `gate` this is no sandbox.** What the gate, the proof and the project's checks run is no longer in the bot's sandbox. It runs as your user. It can change git's settings, and git starts the programs that they name later with your tokens. It can read your files, such as the login of `gh`, and on Linux the environment of the swarm's own process, which holds your tokens. Environment variables with `TOKEN`, `SECRET`, `PASSWORD`, `API_KEY`, `PRIVATE` or `CREDENTIAL` in their names are left out of the gate's own, as for your project's checks. That stops no program that looks for them.

**Which files run.** Yours. It depends on what `core.hooksPath` is:

- **Not set, or a whole path.** The same file that git would run, from where it lies. It need not be tracked.
- **A path in the repo,** such as `.husky/_` or `.githooks`. The gate runs in the item's folder, by the path that git uses, so a hook that finds the repo through `$0` looks at the bot's work. Before it runs, the swarm looks at the hooks folder (for `_`, the folder above it):
  - What git tracks must be as on `main`, in the item's commit and on the disk: a file with the same executable bit and content. Lines that end as on Windows count as the same. The swarm only compares these, and writes none of them. So a file that goes through a git filter, such as one of git-lfs or git-crypt, cannot be part of a gate.
  - What git does not track, such as the files that husky generates, comes from your checkout. While the gate runs, the item's own are set aside. They are put back after, also after a crash.
  - The folder may hold no link, on `main` or in your checkout: a repo with one gets no bot with a sandbox. Put a small file there that runs the other one.

  Your checkout needs the generated files (husky: `npm install`). It need not be up to date with `main`, unless it still tracks a file of the gate that `main` has removed.

**A bot cannot choose your gate, but it can change what the gate reads and runs.** It can change `package.json`, a `Makefile`, `lefthook.yml` or a script that one of them calls. List such files in `risky`, so that a checker reads a change to them before the gate runs, or in `protected`, so that no bot can change them. With husky and many other tools, a gate also runs programs from `node_modules` or a virtual environment of the item's folder. git ignores these, so no checker sees a change there, and neither `risky` nor `protected` does. This is so on Hermes too. The branch protection and the CI of your remote are the gate that a bot cannot reach.

**What the gate gets.** The arguments, the lines on standard input, and `GIT_DIR`, `GIT_PREFIX`, `GIT_EXEC_PATH` and `PATH` as git gives them. The swarm takes these from a `git push --dry-run` just before, so your remote is connected to twice for a push, where it was once. This matters with a key that wants a touch each time. With several push URLs the gate runs once for each. With git 2.54 and newer, `pre-push` hooks from your settings run too, in git's order. One time limit holds for the whole push. The gate runs on your computer, also in a project with a [container](#run-proofs-and-checks-in-a-container), unless it [runs in it](#your-gate-in-the-container). A gate that compares the work with `origin/main` by itself trusts a ref that the bot's code could have moved while the proof or the checks ran it.

**After it has run:**

- What is pushed is the commits that the gate was given, by their ids. A tag or a commit made after that does not go along.
- If it moved `HEAD` or the branch, nothing is pushed.
- The swarm ends what it finds still running from it. A program that has left the item's folder and started a session of its own is not found.
- The output that the swarm keeps has the sign-in part of the remote's URL taken out.

**When it fails,** and the folder had no uncommitted files before, the swarm takes away what the gate left: changes to tracked files, and new files that git does not ignore. Then it runs the gate once more without the item's change. The branch is taken back to where it began, and the lines on standard input say so, as for a new branch. The second run has the same time limit again. There is none after a run that hit the limit.

- If it fails again, no bot is to blame: the item is parked, its work is kept, and you are told. A gate that needs a token ends up here. It can read the token from a file, or use a git credential helper. With `"sandbox": false` and no `gate`, your gate runs as before, and so does the bot, with no walls.
- If it passes, or cannot be run, the bot has its next attempt, with the words of the first run.
- With `local`, a gate that fails on the push to `main` parks the item at once.

Nothing is pushed, and you are told what to do, where the gate cannot be run as git would run it:

- The item changes a file of the gate. Push it or take it over by hand.
- `main` has changed a file of the gate just now, after the swarm merged `main` into the branch. With `auto`, the next try merges it again by itself. Without, the item is parked until you run `swarm retry`.
- A file of the gate is not on the disk as `main` has it.
- Your checkout has a folder where `main` has a file or link in the gate, or the other way round.
- Your checkout still tracks a file of the gate that `main` does not have. Run `git pull`.
- husky 9 has a `.husky/pre-push`, and your checkout has no `.husky/_/pre-push`.
- `core.hooksPath` goes through `..`, `.git` or a link, names the whole repo, or is spelled otherwise than the folder on the disk.
- The hook or its folder leads to where a bot can write, or a relative hooks folder holds a link.
- Something else put the item's folder back while the gate ran there, such as `swarm ui`.
- A `pre-push` command in your settings names a file of the repo or of the git folder (but for its `hooks`).
- git has other settings for hooks in the item's folder than in your checkout.

As with git, a hook that is not executable is ignored, an empty `core.hooksPath` means no hooks, and a repo with no `pre-push` hook has no gate.

A project where no bot with a sandbox has worked pushes as before, unless it has `"gate": true`.

#### Your gate in the container

```json
"container": {
  "image": "my-app:dev",
  "gate": true
}
```

What a bot wrote for your gate, such as a `Makefile`, then does not run as you. The swarm runs the gate by itself, as above, in a new container like a check, and then pushes with no hook.

- **Which files run** does not change. The copy of the item's folder is made while your files of the gate are in place. A hook that lies elsewhere on your computer is there too: that one file, read-only, at the same path.
- **What it gets:** the arguments, the lines on standard input, and `GIT_DIR` and `GIT_PREFIX` as git gives them. `PATH` and git are those of the image. A URL in the arguments is given without its sign-in part. git's folder is there read-only, [with what your remote's address holds](#run-proofs-and-checks-in-a-container).
- **What it can do** is [what a check can](#run-proofs-and-checks-in-a-container): no tokens, none of your other files, and no network unless `network` is `true`. What it writes goes away, but for the folders in `own`.
- **It never runs outside instead.** If Docker is off, the image is gone or the container cannot start, nothing is pushed, and the work waits as for a proof.
- **A gate that cannot work there fails.** It may need a network, a token, `docker` or a program that the image lacks, or upload something, as git-lfs does. Then it also fails without the change, so the item is parked and you are told. Only the one hook file is mounted from elsewhere. So a helper beside it is not there, and neither is a program that a `pre-push` command in your git settings names outside the repo.
- **A hook that skips a step** when a program or a file is missing passes there without it. Look for such lines before you set `gate`.
- **The second run, without the change,** has the folders in `own` as they were set up with the change.
- **Only the `pre-push` gate.** Your other git hooks, such as those for a merge, run as before.

It was tried with a real Docker on Linux, with a small `Makefile` that a hook calls, and a hook outside the repo. Nobody has used it on a real project or on a Mac.

### What a bot on Codex CLI can do

What follows was measured with Codex CLI 0.180.0 on Linux, unless it says otherwise.

- Its commands write only in the item's folder and in a temporary folder of the card alone (`$TMPDIR`). `/tmp` is read-only. It is never asked to approve more, and the option that skips the sandbox is never used.
- **It cannot commit.** The sandbox keeps your `.git` read-only, also the hooks, the settings and `main`. When the bot ends with `done`, the swarm commits all that git does not ignore, as your git is set up, with the first line of the bot's summary as the message. It runs **no git hook** for this commit, also none from your git settings (`hook.<name>.command`). The proof and the checks still run on it, and [your push gate](#your-push-gate) still runs.
- Before that commit, what it adds goes through the same security scan as before the checks. If the scan stops it, nothing is committed and the attempt fails. The same holds for a name that git refuses, a file that cannot be read, and a new file whose name is not UTF-8. A folder of yours that its mode closes is opened first.
- The sandbox also keeps `.codex/` and `.agents/` in the item's folder read-only, so an item that changes them cannot be built, and a bot cannot resolve a conflict there. Codex CLI refuses `rm -f` and `rm -rf`; the bot is told to use `rm` or `rm -r`.
- A merge by code that is cut off, for example by a power cut, is undone before anything else happens in the folder. The swarm merges only into a folder that holds no work outside a commit.
- A builder that answers `blocked` with `review-required:` has handed over finished work, which is committed.
- If its branch conflicts with `main`, the swarm begins the merge before the bot starts, also with `"sandbox": false`, and the bot resolves the files. A file that is binary, or that one side removed, has no conflict marks. The bot is told which, and must change it or name its path in its summary. A name without a `/` or `.` counts only in backticks or quotes. Else nothing is committed and the attempt fails.
- Work that an earlier run left in no commit is committed by itself before such a merge. Where there is no merge, the bot is told which files are there, and they go in with its commit unless it removes them. That includes what a checker left. A repository that was left inside the folder loses its `.git` before the run, and the bot is told of it and of a file that has a filter. If the scan stops work that was left before a merge, the bot is told, and `main` is merged when the work is published.
- The swarm does not begin a merge where git would run a filter or a merge driver of your settings on the branch's files (`git-lfs` and `git-crypt` are allowed), or where it cannot make the folder ready. Then no bot is started, the item is parked with the reason, and no attempt is counted. Merge `main` into the branch yourself. A merge driver of yours stops nothing where git's own text merge finds no conflict. With a git older than 2.38, a file that both sides changed counts as a conflict here.
- A merge that a blocked run left open is gone on with by the next. If `main` has moved, the bot is told, and it is merged again when the work is published.
- A run that is blocked, fails, or is stopped commits nothing. Its work stays in the folder for the next run.
- If the commit fails through nobody's fault, for example because git cannot sign it, the swarm tries again by code before it checks the work, with all its guards and no new run of a bot. If it fails again, the item is parked and you are told why. The work stays as it is and no attempt is counted. A project with `auto` tries again later. For a fix of an open pull request, the pull request stays open and is still watched, and only the check runs again, without a builder, four times at most. Then it is left to you. If a lock of git is in the way, the message gives its whole path. If one git command does not end in 10 minutes, it is stopped and its `index.lock` is removed.
- Before the commit, the swarm looks for git repositories that the bot made in its folder, with no git command. One that git does not ignore loses its `.git`, and the attempt fails.
- A repo with **submodules**, or with **git hooks where a bot could change them** or a [hooks folder that your checkout lacks](#your-push-gate), gets no bot with a sandbox, for the [reasons above](#what-a-bot-on-claude-code-can-do). A bot cannot write your git folder, but it can write the file in a submodule that says where git finds the submodule's settings.
- A repo where a file on `main` goes through a **git filter** of your settings gets no bot on Codex CLI, because the commit would run that program on what the bot wrote. `git-lfs` and `git-crypt` are allowed. A bot that itself gives a file such an attribute fails its attempt.
- **Network is off.** A command cannot download anything, reach another computer, or start or reach a server, also on `127.0.0.1`. Unix sockets are refused. So `npm install`, a test database, a dev server and `swarm ui` by the bot do not work. With `"network": true` a server on this computer could be reached. Reaching another computer was not tried.
- Its commands can read most files that you can read. The logins of Codex CLI and Claude Code, Hermes's keys and profiles, the exams and the state are closed to its commands and to its tool that shows pictures. [A single file can open again](#a-closed-file-that-is-replaced).
- Each run gets a folder of its own as `CODEX_HOME`, so your own settings, rules, hooks, skills and `.env` file are not read. It holds a link to your `auth.json`, so a login that the run renews is renewed in your file, under the same lock that your own Codex CLI takes [45]. With `api_key: true` the key is written into that folder and not put in the environment. The folder is removed after the run.
- Settings in the repo, such as `.codex/config.toml`, are not loaded, and neither is `AGENTS.md` by itself. Plugins, connectors of your account, subagents and memories are off. It has the web only if its Hermes profile has it.
- The settings of the whole computer, in `/etc/codex/config.toml`, are still loaded, also the MCP servers named there. An administrator writes that file. No other MCP server is started.
- The bot's instructions go to the program as one argument, which Linux limits to 128 KB. If its `SOUL.md` makes them longer, no bot is started, the item is parked with that reason, and no attempt is counted.
- What the service said of a failed run is in the card's log, `jobs/<card>.log`, with secrets taken out.
- The sandbox is **not a guarantee**. For anything sensitive, use a separate user or machine.
- With `"sandbox": false`, commands can write and read whatever you can, use the network, and move `main`.
- On macOS the sandbox works another way. The tests of the real program passed there by a job on GitHub. Nobody has tried it there by hand.

### A closed file that is replaced

On Linux both sandboxes close a single file as it is when the run starts. Programs often change a file by writing a new one and giving it the old name. Then the bot's commands can read the new one. This was seen with both programs. It concerns the swarm's state, which is written on almost every pass, and Hermes's `.env` and `auth.json`, if they change while a bot works. A file that did not exist at the start is not closed either. Folders stay closed, so the logins in `~/.codex` and `~/.claude` do. If that is too much, use a separate user or machine.

A project whose [bots work in a container](#let-the-bots-work-in-the-container) cannot use `runners`.

### Cost and limits

- Tokens are counted as for Hermes, and show up in `swarm score`. Each token counts once. Codex CLI says what it used only when a run finishes, so a run of it that fails, times out or is stopped is not counted. [`stop_at`](#stop-a-runaway-run) works for Claude Code and compares runs on the same model name. For Codex CLI it cannot stop a run, because the program says what it used only at the end.
- A usage limit on one program pauses all work, also the bots on Hermes. So does a message about missing money or credit.
- A run that a shutdown stops does not count, up to five times for a card.
- A run that ends without a clear answer is tried once more, then the item goes on as after any failed attempt. A run also ends after the card's time limit.
- **Check the terms of your plan** before you let a schedule use it. We have not read OpenAI's terms. Anthropic says that the advertised limits of its subscription plans assume ordinary, individual use, and it asks developers who build products to use API keys [43]. We found no rule about a scheduled program of your own.

## Editing a request

Editing a request plans it again. Closing it cancels what has not started.

## Several repos in one project

Replace `repo` with `repos`. Each has its own settings, and items can depend on items in another repo.

```json
"repos": {
  "api": {"repo": "~/code/api", "checks": ["make test"], "protected": [".github"], "risky": ["migrations"]},
  "web": {"repo": "~/code/web", "checks": ["pnpm test"], "protected": [".github"], "risky": []}
}
```

## Defaults for new projects

`~/.hermes/swarm/defaults.json` is merged into every project made with `swarm new`, for example `{"review": false}`.

## Updating

`swarm upgrade` fetches the clone you installed from, runs the new version's tests, shows what changed and asks first. `swarm upgrade --back` undoes it. Both wait for a change that is being prepared, tested, published or merged at that moment, also when its project is off or the swarm is paused. They tell you which one it is. A step that has finished or crashed does not hold them up. Once the project is on and the swarm is not paused, an item whose step finished goes on from the saved result, and an item whose step crashed is parked, as always. An exam that runs must end first. Your projects, results and exam tasks are never touched. If the new version seals more of its own files, or you go back from one that does, the swarm stops at the next tick and says that the harness changed. Run `swarm resume` once to go on.
