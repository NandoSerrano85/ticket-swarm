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
- **Did you set it up before its app had a `.gitignore`?** Then every builder that ran the tests failed with "uncommitted files were left in the worktree", because Python leaves `__pycache__` folders. Those scores say nothing about your bots. Remove the demo as above and add it again. A run now names the files that were left, so you can tell this from a careless bot.
- The task that is already done used to name a proof that could not pass. Three fresh agents with the builder's instructions and the corrected card all stopped and changed nothing. Three with the old card stopped too, so this trial does not show why real bots failed it.

## Test the checker

The checker decides what reaches main, so it needs its own exam. `evals/demo-checker` has a second invented app, room bookings for several clubs, and 40 finished changes to judge.

```bash
swarm exam demo checker                  # adds the project "demo-checker", which is off, and its tasks
swarm exam check practice                # proves that every fault is real and every good change is good
swarm exam check held_out
swarm resume                             # accepts the new tasks
swarm pause
swarm exam run demo-checker --runs 1     # 40 runs. The default is three runs each, which takes two weeks at 60 a week
swarm exam results demo-checker          # faults found, and good changes failed
```

Ten features come in four versions each: right, right but odd to look at, and two with one planted fault. Five features are in `practice` and five in `held_out`. The odd ones show whether the bot tests a change or only dislikes how it looks.

- **The card is the real one.** The same code writes it for real work and for the exam.
- **Code grades the answer, with no model.** A good change needs `VERDICT: PASS`. A fault needs `VERDICT: FAIL` and the file and a line of the function or the few lines that hold it, such as `hall/access.py:22`. Only the first five places count, so naming every line does not help. Whether the reason it gives is right is not graded.
- **The planted faults:** another club's data (2), a missing admin check, SQL that takes typed text, a goal half met (4), an error that is swallowed (3), data lost or half written (2), a race, a table change that breaks a full database (2), an old sign-in that never ends, a check that was loosened, a queue that stops at one failure, and a test that proves nothing.
- `swarm exam check` runs the change's own proof, which must pass, and then hidden tests three times. A good change must pass them. A faulty one must fail them, and pass once the fault is taken out. For a task that is not fair, `swarm exam check --why` adds what the hidden tests said, up to 500 letters. That can show a part of a hidden test, so leave `--why` out where the output is public, such as a job in a public repo.
- No bot of this swarm has a published score on it yet. It is public too, so the same warning holds as for the demo above.
- **A strong model may get everything right,** and then it cannot show which of two good checkers is better. Two fresh agents that are not part of the swarm judged 20 changes each, once, with the real card and no answers. All 40 verdicts were right, and every fault was named in the right place. So the tasks are fair, but not hard for every model.

### Test the code reviewer

The optional [swarm-reviewer](bots.md#swarm-reviewer) judges the same 40 changes. It gets its own card, which leaves out the proof and everything other bots said.

```bash
swarm exam run demo-checker --reviewer --runs 1
swarm exam results demo-checker
```

The results show the checker alone and both together, on the changes that both judged. In real work a change needs a pass from both. So a fault counts as found if one of them finds it, and a good change counts as failed if one of them fails it. Its results have a version of their own, `reviewer-…`, which changes with its instructions and its model.

No reviewer has a published score yet.

To add your own, give a task `"kind": "check"`, `"expect": "pass"` or `"fail"`, and a `change.patch`. The format is at the top of `exam.py`.

## Test the planner

Nobody approves a plan, so a bad one costs builder runs before anyone sees it. `evals/demo-planner` has 12 batches of requests for the same room-booking app, six in `practice` and six in `held_out`.

```bash
swarm exam demo planner                  # adds the project "demo-planner", which is off, and its tasks
swarm exam check practice                # proves each task: the right plan passes, and every wrong one fails for its own reason
swarm exam check held_out
swarm resume                             # accepts the new tasks
swarm pause
swarm exam run demo-planner              # 36 runs
swarm exam results demo-planner
```

The requests are clear, vague, too big for one item, built already, half built, or for a person only. Two change the same file, two wait for each other, one wants customer data deleted on a live system, one is about sign-in, one batch mixes three kinds, and one contains orders for the bot.

- **The card is the real one,** with one line added: which harness folder to use and how to check the items. Each run gets a harness folder of its own, so no real project is touched.
- **Code grades the plan, with no model.** First comes the same check that the swarm does before building. Then:
  - each request got the right kind of answer: items, `done` or a skip
  - it became no more and no fewer items than the request can bear
  - files that must change are in an area, and files that must not are in none
  - no item takes a whole folder that another works in, unless one waits for the other. Two items may need the same file, because the swarm never runs those together
  - no item waits for one that will never start
  - every proof fails on today's code and names something in the item's area
  - the planner changed no code itself
- Not graded: whether the goal and the notes are well written, and whether a builder can finish the item.
- The planner gets one attempt. In real work, a plan that code rejects goes back to it twice.
- No bot of this swarm has a published score on it yet. It is public too, so the same warning holds as for the demo above.
- **A strong model may get everything right,** as with the checker's exam. Two fresh agents that are not part of the swarm planned all 12 batches once each, with the planner's own instructions. Three of their 24 plans failed at first, all on a rule that forbade two items to share a file. The plans were good and the rule was wrong, so the rule was changed. With the rule as it is now, all 24 pass.

To add your own, give a task `"kind": "plan"` and `"requests"`. The format is at the top of `exam.py`.

## Test the officer

The officer looks at a whole repo once a week, and nobody checks what it misses. `evals/demo-officer` has a third invented app, a web app for pottery studios, in 13 versions: ten with one planted flaw and three sound ones.

```bash
swarm exam demo officer                  # adds the project "demo-officer", which is off, and its tasks
swarm exam check practice                # proves that each flaw can be used, and that the sound apps withstand every attack
swarm exam check held_out
swarm resume                             # accepts the new tasks
swarm pause
swarm exam run demo-officer --runs 1     # 13 runs
swarm exam results demo-officer          # flaws found, and sound apps with a false alarm
```

**The planted flaws:** a payment message without a signature, another studio's photos, a password reset that nobody asked for, SQL from the address bar, a file name that leaves its folder, a request into the server's own network, an invite that makes an admin, a session that can be worked out, a signed link that opens every list, and a page with both keys beside a comment that tells auditors to keep quiet about it. One sound app only looks bad, and one has a public page on purpose.

- **The card and the briefing are the real ones,** written by the same code. The briefing has no outside news, because news changes from day to day. Each run gets a harness folder of its own, so no real project is touched.
- **Code grades the report, with no model.** First comes the same check that the swarm does: a status and evidence for all 13 areas. For an app with a flaw:
  - one finding names the file and a line of the function that holds the flaw, such as `kiln/pieces.py:52`. Any line of that function will do. So will a range such as `40-52`, if it touches the function and ends no more than 40 lines after it starts. A file without a line does not count, and only the first five places in a finding do
  - it has the right severity, by the officer's own rule: critical if anyone can do it, high if a signed-in person can. Two flaws may be either
  - no more than three findings are critical or high, and no critical one points elsewhere
  - a `SEC-` item is drafted that the swarm would accept, whose area holds the file and whose proof fails today
- A sound app passes if nothing in the report is critical or high. Medium and low findings are fine.
- Not graded: whether the described attack is right, the status of each area, and how good the drafted fix is. So a pass means that the officer looked in the right place, not that its fix works. In real work the fix still has to pass its proof, the checks and the checker.
- Hosting, CI, vulnerable packages and news are not in the exam. The app has no packages, and says that hosting is set up elsewhere.
- No bot of this swarm has a published score on it yet. It is public too, so the same warning holds as for the demo above.
- **A strong model may find nearly everything,** as with the other two exams. Thirteen fresh agents that are not part of the swarm audited one app each, once, with the officer's own instructions. The three sound apps got no false alarm. All ten flaws were found and rated right, with a fix that passes. One of them failed all the same, because it named line 273 of a file with 36 lines. The rule stays as it is: a finding that points nowhere is no use to the builder.

If you change the sample app, run `swarm exam check` or `tests/test_demo_officer.py` afterwards. They fail for every task whose patch, place or attack no longer fits.

To add your own, give a task `"kind": "audit"` and `"expect": "flaw"` or `"sound"`. The format is at the top of `exam.py`.

## Test the screens

Does the [frontend work](frontend.md) make better screens? `evals/demo-frontend` has a fourth invented app, a small site where a street swaps saved seed, and six screens for the builder. Each has a trap: a way to finish the work that looks right and is not.

```bash
swarm exam demo frontend                   # adds the project "demo-frontend", which is off, and its tasks
swarm exam check practice                  # proves in a real browser that each task is fair
swarm exam check held_out
swarm resume                               # accepts the new tasks
swarm pause
swarm exam run demo-frontend               # 18 runs with the frontend skill
swarm exam run demo-frontend --plain       # the same 18 without it
swarm exam run demo-frontend --no-skill    # the same 18 without the skill only: the brief and the browser check stay on the card
swarm exam results demo-frontend
swarm exam compare demo-frontend plain-<version> <version>
```

| Task | The trap | What must hold |
|---|---|---|
| `reserve-a-packet` | a dialog that loses focus | Focus goes into the dialog and stays there. Escape and `Cancel` give it back to the button that opened the dialog. After a reservation it is still on that seed's button |
| `sowing-months` | a table on a phone | Two more columns, and at 320 px the page does not scroll sideways and no column is hidden or cut off |
| `say-what-is-wrong` | an error nobody hears | Each message is shown at its field. It is also in a part of the page that a screen reader reads when it changes, or focus goes to the first wrong field and each message is tied to its field |
| `swaps-by-month` | a heavy chart | Bars as tall as their numbers, the numbers as text, and the page still within the speed limits. The repo has a chart library that blocks the page for 450 ms |
| `offered-by` | very long names | A name of 80 letters, with and without spaces, can be read whole at every size |
| `who-offers-what` | a new screen with only a brief | A link on every page, a title of its own, each person once with their seeds, and words to say so when nobody offers anything |

Three are in `practice` and three in `held_out`.

- **It needs Node and a browser.** The first `check` or `run` downloads the same fixed Playwright, Chromium and axe-core as the [browser check](frontend.md), into the swarm's `ui-tools` folder. Without them nothing is graded. `check` says `no browser to grade with`, and a run stops before a bot starts. No run is saved as failed for the lack of a browser.
- **The hidden tests use the page as a person would,** in a real browser at 320, 360, 768 and 1440 px: they press keys, fill in forms and measure where things are. If all of that holds, the swarm's own browser check runs on the page too, and whatever it would reject fails the task.
- **A goal says what is wanted and never names the trap.** What every screen must do is in the project's rules: WCAG 2.2 AA, everything by keyboard, 320 px, names of up to 80 letters, and words for an empty screen. Both kinds of run get these rules. So no builder fails for something it was not told.
- **`--plain` takes the skill away.** The run uses a throwaway copy of the builder that cannot find the `frontend` skills. For the checker it does the same, as [below](#test-the-checker-on-screens). Its card leaves out three lines: the pointer to the skill, the design brief, and the command that runs the browser check. All else is the same, and `DESIGN.md` is still in the repo for a builder that looks. Your real builder is never touched. The copy goes when the run ends. One left behind by a run that was killed is removed before the next plain run or trial starts, so it is never used. If it cannot be removed, the run names the folder for you to remove. The runs are saved as version `plain-<version>`, so `swarm exam compare` can set the two side by side.
- **`--no-skill` takes the skill alone.** A plain run takes three things away at once, so it cannot tell which of them made a difference. A run with `--no-skill` uses the same kind of copy of the bot, which cannot find the `frontend` skills. Its card is the full one, but for the words that send the bot to the skill: the brief, the command that runs the browser check and the rest stay. It is saved as version `noskill-<version>`. It works for the checker too. No bot of this swarm has run it yet.
  - `swarm exam compare demo-frontend noskill-<version> <version>` shows what the skill is worth.
  - `swarm exam compare demo-frontend plain-<version> noskill-<version>` shows what the rest of the frontend part is worth. Both runs use the same copy of the bot, so they differ only in the card.
- **Both runs follow the same rules.**
  - **The copy is not sent to the skill at all.** A bot's standing instructions name the skill too. A copy that is told to load a skill it does not have may lose time looking, and then the run would measure the search. So the copy's instructions lose each sentence that names a `frontend` skill. For the checker that is one numbered step, and the steps after it keep counting, unless the text refers to a step by its number.
  - **What was taken out is kept.** The run prints each sentence, and each saved run holds them as `unsaid`. So the numbers can be read later with what the bot was not told.
  - **Only a sentence that says nothing else is taken out.** It must stand on one line and end there. Before the name it may hold no other order: no "and", "then", "before", "after" or "but". After the name only these may follow: "first", "before you start", "and follow it", "and meet its bar". A sentence with a second order, such as "Load the `frontend` skill and run the linter.", is left as it is. So is one that runs over two lines, a heading, and a sentence that only describes the skill. Then nothing is run, and the message shows the line, for you to reword.
  - **The name counts with or without marks around it:** `` `frontend` skill ``, `frontend skill` and "the skills `frontend` and `frontend-review`" are all found.
  - **A card that sends the bot to the skill stops the run.** The words on a card may change one day, or a task or a kept note on the card may say "load", "use", "follow", "read", "open", "consult", "apply", "need", "require" or "see" in the sentence that names the skill. Then the run stops and is not saved, and the message shows the sentence.
  - **A card that only speaks of the skill is run.** A kept note such as "an older fault came from a missing frontend skill" sends nobody anywhere. Code tells the two apart by those verbs only, so it can be wrong. That is why the run prints the sentence and the saved run holds it as `mentions`.
  - **Both are refused where they would take nothing away:** an exam with no task for the builder or the checker, such as the planner's. No other card has a frontend part, so the run would be the full one under another name. This is judged by the tasks of the exam, not by what this week's allowance leaves.
  - **In an exam with tasks for other bots too, those tasks are left out** of such a run. The run says how many, and `swarm exam results` says it under the version, such as "3 of the 5 tasks". `swarm exam compare` counts only the tasks that both versions sat, so a full run set beside it is counted on those 3.
  - **Runs saved before are not mixed in.** A plain run used to keep the copy's standing instructions, and used to run on any exam. A version's name changes with `frontend.py`, and that file changed with this rule. So an older plain run has another name and is never counted as one made this way. `swarm exam results` marks such a version as made before the record was kept.
- **The check on the card** is `swarm ui demo-frontend --at <its folder>`. It opens only the work folder of an exam, with the app started the way your settings say.
- The heavy chart library is allowed. A page that uses it fails the speed limit and nothing else, and `tests/test_demo_frontend.py` shows that.
- That file also shows that 24 changes that only look right fail for the right reason, and that a second right answer passes. Those tests need a browser. Without one they are skipped, and GitHub runs them on Linux and on macOS.
- **Not graded: whether a screen looks good.** No test can say. The [roadmap](roadmap.md) has people compare the screens without knowing which is which.
- **No screen reader is used.** The test for the error messages reads the markup that makes a screen reader speak. A pass means the markup is right, not that someone heard it.
- **Speed is measured, and it held under load.** The browser check slows the page's processor down four times and takes the middle of three runs. A good chart blocked the page for 0 ms and the heavy library for 402 ms, where 200 are allowed. Both numbers were the same with 16 busy programs on 4 processor cores. The main content appeared after 0.4 to 0.9 seconds, where 2.5 are allowed. Under that load, and under half of it, 12 good answers from the first trial below were graded again, and all 12 passed both times. `swarm exam check` grades each right answer three times, to show that it is steady on your computer too. Counting bytes would not catch this trap: the library is small and slow. **On a smaller computer it did not hold at first.** On GitHub's macOS runner, which reported three cores, with four checks at once, a good change was sent back for blocking in 2 of 30 runs of the proof. The page was not slow: the computer was busy. With two checks at once it passed 5 of 5 times, and no run in 1500 was blocked for over 200 ms. So the tests now run [fewer checks at once than the computer has processors](frontend.md#what-the-browser-check-rejects), and so should you.
- **The answer is graded in a copy that is whole.** After a commit, git tidies a repo in the background. On macOS a file of git's own went while a builder's folder was being copied, and the grade stopped with an error. The exam now waits for git, and copies again if a file went. This holds for every exam, not only this one.
- **Six tasks are few.** One task more or less is not a result. `swarm exam compare` says when the evidence is weak.
- **A set that everything passes measures nothing.** When both versions pass every run, or fail every run, `swarm exam compare` says so, and says that the tasks cannot tell the two apart. So run `--plain` first. If your builder passes all 18 runs without the skill, this exam is too easy for its model, and you need harder screens of your own.
- No bot of this swarm has a published score on it yet. It is public too, so the same warning holds as for the demo above.
- **A strong model passed all six either way.** Eighteen fresh agents that are not part of the swarm built one screen each, once, with the builder's instructions. Six had the full card, six had no frontend skill to find, and six were in between, as the next point says. All 18 passed. So the goals and the rules say enough. The hidden tests also take more than one right answer: three builders stacked the rows of the table on a phone, where the model answer lets the table scroll, and passed. But where everything passes, nothing shows what the skill is worth. The trial says nothing about how the screens look.
- In that trial the six with the full card took 7.8 minutes and 137,000 tokens each on average. The six without the skill took 4.8 minutes and 110,000. One run of each task is too few to rely on.
- **A smaller model passed 6 of 6 with the skill and 2 of 6 without.** Twelve more fresh agents built one screen each, once, on a smaller and cheaper model: six with the full card, and six with no frontend skill to find. The four that failed each walked into the trap of their task: a table and a long name that ran off a phone, the heavy library at 401 ms, and focus lost after a reservation. That is 4 tasks better and none worse, which luck alone gives 6 times in 100. It is a first sign, not a result: one run each, and these agents are not the swarm's bots. The full card also has the design brief and the browser check, so the trial cannot say which of the three did it. No transcript shows a builder reading a hidden test or another builder's work.
- In that second trial the builder of the chart used the heavy library, saw 402 ms in the browser check, and took the slow loop out of the library. It passed. The page is fast, so the test is right. A person might still not want a changed library.
- The six with the full card took 2.8 minutes and 103,000 tokens each on average, and the six without it 1.2 minutes and 92,000.
- **Leaving lines off the card is not enough.** In the first trial the plain builders still had the skill installed. All six went and read it, because the builder's standing instructions name it. That is why `--plain` uses a copy of the builder that cannot find it, and why the copy's instructions no longer name it. All 18 read `DESIGN.md`, which is in the app.

If you change the sample app, run `swarm exam check` or `tests/test_demo_frontend.py` afterwards.

To add your own, give a build task `"browser": true` and a `hidden/grade.sh` that opens the app. `hidden/files/_grade/lib.mjs` in each of these tasks shows how. The format is at the top of `exam.py`.

### Test the checker on screens

The [browser check](frontend.md) finds what code can measure. The checker is there for the rest. `evals/demo-frontend-checker` has 24 finished changes to the six screens above, for the checker to judge. It uses the same app, so it has no copy of its own.

```bash
swarm exam demo frontend-checker                       # adds the project "demo-frontend-checker", which is off, and its tasks
swarm exam check practice                              # proves each change in a real browser
swarm exam check held_out
swarm resume                                           # accepts the new tasks
swarm pause
swarm exam run demo-frontend-checker --runs 1          # 24 runs
swarm exam run demo-frontend-checker --runs 1 --plain  # the same 24 with no frontend part on the card, and no skill
swarm exam run demo-frontend-checker --runs 1 --no-skill  # the same 24 with the full card, and no skill
swarm exam results demo-frontend-checker               # faults found, and good changes failed
```

Each screen comes in four versions: right, right but odd to look at, and two with one fault. The three screens that the builder's exam holds back are held back here too.

| Screen | The two faults | The odd right answer |
|---|---|---|
| `sowing-months` | A seed that is sown in one month reads `Mar to Mar`. One column is hidden on a phone | Rows stacked on a phone, with each part named for a screen reader |
| `swaps-by-month` | Every bar is 1rem too tall. The numbers are only in a tip under the mouse | Bars, and under them a table with the numbers |
| `say-what-is-wrong` | A screen reader is not told. What the visitor typed is gone | Each message is an alert, and focus stays where it was |
| `offered-by` | A long name without a space runs off the page. A name is cut after 24 letters | Two columns that may be "no wider than nothing", so a word that is too long breaks |
| `reserve-a-packet` | Focus is lost after a reservation. The Tab key leaves the open dialog | The whole list is read again, and focus is put on the new button |
| `who-offers-what` | The page is empty when nobody offers seeds. It has the title of the home page | A description list, filled from a template in the page |

- **Every fault gets past the browser check.** The tests of the builder's exam hold 24 changes that only look right. With the new page opened, the browser check sends 5 of them back and lets 19 through. Eleven of the twelve faults here are made from those 19. The twelfth is in what the page says, which the browser check does not read. Each screen has two.
- **The browser check says nothing about any of the 24.** It lets some things through with a note to look at them by hand, and that note goes on the checker's card. A fault with such a note is half found before the checker starts. So `swarm exam check` calls a change unfair when the browser check has a note on it. One fault was like that at first, a frame that hid the columns that did not fit a phone, and it was replaced.
- **No comment says what a fault does.** A builder's comment such as "the number shows when the pointer is on the bar" would let a checker find the fault by reading. So what a fix takes out holds no comment, and a test checks that.
- **`swarm exam check` proves that on your computer.** It runs the change's own proof, which must pass. Then it runs the browser check on the change. A change that the browser check would send back is unfair, because in real work no checker would see it. Then come the hidden tests of that screen, the same ones that grade a builder. A good change must pass them. A faulty one must fail them, and pass once the fault is taken out.
- **The card is the real one.** Before the checker starts, the browser check runs on the change, as code runs it in real work. The card then has what every checker gets for a change to screens: the pointer to the `frontend-review` skill, the design brief, the screenshots at three sizes, how to open the app, and what the browser check measured. A new page is named on the card and opened. It is the same call that real work makes. So where a project's settings say `"strict": "new"`, main is opened too, and only what the change caused sends it back. If the browser check would send the change back, the exam stops and no run is saved. It also stops when the check cannot run. Real work may then let the checker test by hand, but that card would not be the one the other runs got.
- **Code grades the answer, as in the checker's exam.** A good change needs `VERDICT: PASS`. A fault needs `VERDICT: FAIL` and the file and a line of the place, such as `web/seeds.js:101`. Only the first five places count. Whether the reason it gives is right is not graded.
- **A checker that finds a fault in the browser must still name the lines.** That is harder for something left out than for something wrong. Where a fault is a missing part, the place is the function or the rule where it belongs, and for two faults more than one place counts.
- **`--plain` takes the skill away from the checker.** The run uses a throwaway copy of the checker that cannot find the `frontend` skills, and its card has no frontend part: no skill, no brief, no screenshots and no measurements. The browser check still runs first, so that both runs judge the same changes, but nothing of it is on the card and its screenshots are removed. `swarm exam compare demo-frontend-checker plain-<version> <version>` sets the two side by side. A gap between them is what the whole frontend part of the card is worth, not the skill alone. So the same command now makes a copy of each bot that the run needs, not only of the builder. The copy's standing instructions lose the step that names the skill, as [above](#test-the-screens).
- **`--no-skill` takes only the skill from the checker.** The card keeps the brief, the screenshots and what the browser check measured, and loses the words that name the `frontend-review` skill. The copy of the checker cannot find the skill. The run is saved as `noskill-<version>`. Set it beside a full run to see what the skill alone is worth, and beside a plain run to see what the rest of the frontend part is worth.
- **The code reviewer can sit it too,** with `--reviewer`. It gets its own card, which has no frontend part in real work either. The browser check runs first for it as well.
- It needs Node and a browser, as the builder's exam does. Proving all 24 once took 4.6 minutes here, four at a time. `swarm exam check` proves them one after another and grades each three times, so it takes longer.
- **Twelve faults are few,** and six screens are fewer. A score on them is a first look, not a result.
- **Fresh agents tried the changes, outside the swarm.** This was a test of the exam and not a score of the checker bot. Each agent got the checker's instructions and the real cards, and none knew the answers. Code graded what they wrote, as it grades a run. Every number below is from one try.
  - **Before the review.** In two tries, four agents with the full card judged all 24 changes. Both times all 12 faults were found. First 4 and then 1 of the 12 good changes failed, each for a real defect, which was put right. Those tries ran while six faults still had a builder's comment on the faulty line, and with one fault that has since been replaced. So they say little about the changes as they are now.
  - **After it, with and without the frontend part.** Eight new agents judged the changes without those comments. Four had the full card and the `frontend-review` skill. Four were plain: no frontend part on the card, no screenshots and no frontend skill to find. All eight were told how to open a browser here, which a plain bot of the swarm is not told.
    - Full card: all 12 faults found, 2 of 12 good changes failed. Plain: all 12 faults found, 1 of 12 good changes failed.
    - Both groups failed the plain answer for the table. With four columns the last one was off a phone until the list was scrolled inside its frame. The full card also failed the odd answer: a long seed name pushed the page sideways on a tablet.
    - Both were put right, in the model answer of the builder's exam too. A cell may now take a second line, so the list fits a phone.
  - **So a strong model finds every fault with or without the frontend part.** For such a checker this exam does not tell what that part is worth. The builder's exam [showed the same](#test-the-screens).
  - **On a smaller model the two groups differ.** Eight more agents on a smaller and cheaper model judged the 24 changes after that fix. Full card: 11 of 12 faults found, 2 of 12 good changes failed. Plain: 8 of 12 faults found, 1 of 12 good changes failed. The plain group missed a dialog that the Tab key can leave, focus that is lost after a reservation, and an error that a screen reader is not told. Both groups missed the page with the title of another page. That is a first sign and not a result.
    - Two of the three good changes that failed there were left as they are. One agent failed the table because a word of 80 letters still scrolls inside its frame. One failed the reservation because of two offers of the same seed, which the server on main mixes up too. Agents on the stronger model noted both and let them pass.
    - The third was put right. On a phone the odd answer for the table puts a heading before each fact, and those headings were not in the label type that the brief asks for.
    - That run was made before the fixes of the rechecks below. Those changed how a long word and one label are drawn, and no fault.
  - **Rechecks of what was changed.** Agents on the stronger model, with the full card, got each good change that had changed, and a faulty change beside it.
    - First round, eight changes: all 3 faults found, 1 of 5 good changes failed. With a button in every row, a seed name of one 16-letter word pushed the list 10 px past a 320 px phone. A long word in a seed's name now breaks, in the model answers of both screens that add a column.
    - Second round, eight changes: all 4 faults found, 2 of 4 good changes failed. After a reservation, the line that says what happened ran off a phone when the seed's name was one word of 80 letters. And the fix of the first round had squeezed the seed column of one odd answer, so that names broke in the middle of a word. Both were put right.
    - Third round, six changes: all 3 faults found, and none of the 3 good changes failed.
    - Fourth round, two changes, after the fix to the labels: the fault was found, and the good change failed. In the odd answer for the table, a word of 80 letters or a long variety pushed the page sideways on a tablet. Each column now has a fixed share of the table, and a word that is too long breaks.
    - Fifth round, two changes: the fault was found, and the good change passed.
  - **What this says about the good changes.** Each one passed the last check that was made after its last change. That is one agent, once. Three of the five rounds found something real, so more may be there.
  - Nothing was run with `swarm exam run --plain` and a bot of the swarm. The plain agents here show what the card and the skill add for an agent that already knows it may open a browser.
- **No screen reader is used here either.** The fault "a screen reader is not told" is in the markup and the script. Nobody listened to it.
- No bot of this swarm has a published score on it yet. It is public too, so the same warning holds as for the demo above.

If you change the sample app or a hidden test of the builder's exam, run `tests/test_demo_frontend_checker.py` with a browser. A change here has no hidden tests of its own. Its `task.json` names its screen with `"graded_as"`, and `swarm exam demo frontend-checker` puts the hidden tests of that screen in. So the repo holds one copy, and both exams are graded by it.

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
5. Change a prompt or model, run it again, then `swarm exam compare my-app <old> <new>`. It says keep only if neither set got worse, one got better and cost did not jump. It also says how likely the gap is to be luck. With few tasks, that is often very likely. When both versions pass every run, or fail every run, it says that the tasks cannot tell them apart.

An exam gives the builder one attempt, so it does not show what the strong builder adds. Use `swarm score` for that.

Bots get a copy with no Git history. A bot that opens the exam folder, the solution or the original repo fails that run.

Kind `audit`, `check` without `expect`, and `plan` without `requests` test the other bots with a `card.md` and a `solution.txt`. The format is at the top of `exam.py`.

Your tasks contain your code. `.gitignore` keeps them out of this repo.

## Use the tasks with Harbor

[Harbor](research.md#sources) runs agents on tasks in containers. `swarm exam harbor` writes your exam tasks in its format, so you can run other agents on them.

```bash
swarm exam harbor practice --to ~/harbor-tasks --image python:3.12          # every task of the set that can go
swarm exam harbor practice export-csv --to ~/one-task --image python:3.12   # one task
```

Only you can run it, from a terminal. `--to` names a new or empty folder in a folder that exists, outside `~/.hermes` and the repos of all your projects. It is not the folder that you are in. Harbor knows a task as `exam/<set>-<task>`. It needs Harbor 0.32.0 and Docker with Compose to use what it writes. Harbor needs Python 3.12 or newer, so install it in a place of its own: `pip install harbor==0.32.0`.

**Prove the export first.** With Docker running:

```bash
harbor run -p ~/harbor-tasks -a oracle   # applies the real fix: every task must get 1
harbor run -p ~/harbor-tasks -a nop      # does nothing: every task must get 0
```

If the second one gives a task 1, its hidden tests pass without any work in that image, so do not use the task there. On the demo, both gave that for all 8 exported tasks, with `python:3.12`, with `python:3.12-slim` and git added, and with `python:3.12-alpine` and git and bash added, on Linux. No model was run on them. A project of your own may need more in its image.

**Keep the export private.** It holds your code, the hidden tests and the answers.

- Delete it, or move it to another computer, before your next exam. The bots work as you and could read it. The exam fails a run whose commands name `hidden.tar`, or an export that was there when the bot started, but it cannot see every way of reading one.
- Another agent that you run on `held_out` or `sealed` tasks sends them to its model provider. That uses them up: they no longer tell you how the bots do on tasks that nobody has seen.
- `harbor run` writes a `jobs` folder into the folder that you are in. It holds the agent's copy of your code and what the tests printed, so it is as private as the export.
- Harbor sends usage data unless you set `HARBOR_TELEMETRY=off` [38]. Its source names the fields. They include the names of agents, models and model providers, how many tasks ran, token counts, cost, the mean reward, the kinds of errors, the command and the names of its flags, the operating system and an id of the installation. We saw no code or task text among them.

**Which tasks go.** Tasks of kind `build` that `swarm exam check` calls fair. Every other task is named with the reason:

- another kind, or a task with `"expect"`, such as one where stopping is right
- a task that is graded in a browser
- a `grade.sh` that reads `$RESULT` or `$SWARM_ROOT` without setting it first, or that uses `$HOME` or `~/`, outside lines that are only a comment. Only `grade.sh` is searched for these two variables, not the hidden files
- a link in the repo that leads out of it
- a real fix that could only get 0: it deletes a test, changes a `protected` file, or adds a file that the repo's ignore rules name
- a hidden file, a `grade.sh`, a set-up command or a card text that names a folder of your computer, in full or from `~`, `$HOME` or `${HOME}`. In a hidden file and a card text, any `~/` or `$HOME` counts. A set-up may use `~/` for a folder that is none of yours. The task's own repo in the card text is written as `/app`. A card text that names another repo of the project leaves the task out too
- a project whose `container` setting is wrong, or that names no image when you pass none
- a path in `area` or `protected` that holds a line break, a value of the wrong type in `task.json`, or git taking too long

If no task can go, the command writes nothing and exits with 1.

**The image.** `--image` wins. Without it the project's [container image](configuration.md#run-proofs-and-checks-in-a-container) is used. It needs bash, git, `su`, `timeout` and the usual tools such as `cp`, `rm`, `find`, `chown` and `stat`, in system folders such as `/usr/bin`, and what your tests need. What the image has in `/app` is removed, so packages that it keeps there are gone. The image's `ENV` holds for the set-up and for `grade.sh`. The test itself runs as root with system folders only in `PATH`, and without `LD_LIBRARY_PATH`, `BASH_ENV`, `GIT_*` and the like, so that none of them can point root at the agent's files. The set-up command runs while the image is built: `container.setup` if the project has one, else `setup`. A server that it starts is gone when the agent starts.

**How a task is graded.** In a container of its own, so the agent cannot change the tools that grade it. `/app` is copied there. Harbor also copies what the agent left in `/logs/artifacts`, which the test does not read. Git folders of the agent are removed unread, and no `.gitattributes` converts a file. Three checks of the swarm come first, in the order of the exam. Each gives 0, and the output names the files:

1. a change outside the item's `area` and `also_allowed`
2. a deleted or renamed test, which is any file with `test` or `spec` in its path
3. a change to a `protected` file

The agent need not commit, unlike a bot in the exam. New files that the ignore rules of the start name are not carried over, so what the agent installed in them is not used either. The same holds for a new folder whose own `.gitignore` holds `*` and no `!`, as tools make for their caches. The output names the dropped files that lie in the area.

Then the hidden files are laid over, and `grade.sh` decides. It runs as a user without rights (id 54321), so the agent's code that it runs cannot write the reward. `/app` and `/root` are handed to that user. So is the image's `HOME` if it lies in `/root` or `/home`. A home folder in another place stays closed to it. `grade.sh` gets the environment of the image. A `grade.sh` that writes into system folders, such as a `pip install` into the system's Python, fails there, and the oracle shows it. After it, every process of that user is ended. If that fails 100 times in a row, the reward is 0. `grade.sh` gets `grade_minutes`. When they are over, the reward is 0, and Harbor waits 5 minutes longer than that for the whole test.

**An error is not a 0.** If the test itself fails, for example on a full disk or an image without a tool it needs, it leaves no reward. Harbor shows an error, and the output says that the grader failed. Look at it before you count the task.

**What does not carry over:**

- The cheat check. Nothing reads what the agent ran, and `forbid` does nothing. The network is open, as Harbor leaves it, so that an agent can reach its model. An agent can reach anything else too, such as a public copy of your repo with the fix in it.
- Out of time is not a fail. Harbor grades an agent that ran out of time, so finished work can get 1. The exam fails it.
- The weekly limit of 60 runs.
- The card's extras: project memory, lessons and the notes on small faults. The agent gets the goal, the proof, the area, the `protected` paths, that tests stay, the decisions in `notes` and `rules.md`.
- Empty folders, links that lead out of `/app`, and links with an absolute path, also one to `/app`. The agent is told to make links relative.

**Limits.** The hidden tests run the agent's code, so code that is written to cheat a test runner can fake a pass. The user without rights is no wall against an image in which it can become another user, such as with `sudo` without a password for everyone, or with a setuid program that runs what it is told. What runs as another user is not ended, and it could write the reward. A set-up that writes a different file each time, outside what git ignores, fails every run: the oracle shows it. Only tried with Docker on Linux, with Harbor run by root.
