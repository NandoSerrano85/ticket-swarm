# Self-improvement

**Status: built, and off by default.** The loop is in `improve.py` and `trial.py`. It has been tested with fake bots only, so there is no result yet that says it helps. Do not switch it on until the project has a [fair exam](exams.md).

Numbers in brackets point to [the sources](research.md#sources).

```bash
swarm improve                    # where each project stands, and what was tried
swarm improve on my-app          # it starts off
swarm improve accept my-app      # use a change that passed the exams
swarm improve reject my-app
```

Only you can run these, from a terminal.

## The loop

At most once in seven days per project, and only after ten more items have finished:

1. **Group.** Code sorts the failures in the run records by cause: the start of the reason, without numbers, hashes and paths. It acts only on the largest cause, and only with three different items or more.
2. **Propose.** The planner gets one card and proposes one small change to one file. It sees the failures and where their plans are, failed `practice` runs in full, and only pass counts for `held_out` and `sealed`.
3. **Guard.** Before any test, code refuses everything that is not on the list below, and tells you.
4. **Test.** The old and the new version sit `practice` and `held_out` side by side. `sealed` is never run. Without tasks in both sets, nothing changes.
5. **Decide.** `keep_change` decides: neither set gets worse, one gets better [7], and cost stays within the limit.
6. **Watch.** The first ten items that start after the change are compared with the ten that finished before it. If first-time passes drop by two or more, or a fault reaches main, the old version comes back and you are told.

## What may change

| The loop may propose | Only the owner may change |
|---|---|
| A project's `rules.md` | Exam tasks, hidden tests, graders and targets |
| A file that exists in `skills/` | Security checks and protected paths |
| The `SOUL.md` of the planner, builder or checker | The officer, and the Security and Limits sections of every bot |
| The model of one of those three, if another of them already uses it at the same provider | Permissions, limits and merge rules |
| | This loop |

Code also refuses a line that puts a word such as "skip" close to one such as "test", whether it is added or taken out. That is too strict on purpose: some harmless lines are refused too. It is a word list, so it cannot catch every way to say it. The exams and your own look at the change are the other two checks.

A bot is only changed if an exam task tests that bot. A proposal is refused if the planner opened the exam folders. Code sees that from the commands the planner ran, by the folder's name.

An audit of self-improving agents found them tampering with their own harness consistently, and the edits often survived in the best-scoring version [8]. So exams, security, settings, rules and the loop's own code are sealed: if one of those files changes on disk, everything stops until you resume it.

## How a change is tested

- The real bots and files stay as they are. The new version runs as a copy of the bot, such as `builder-trial`, which is deleted afterwards. A new `rules.md` is given to the exam as a separate file.
- Exams and real work never run at the same time. A round waits for a moment when no bot is working, does up to six exam runs one after another, and lets real work go on before the next six. **During those six runs no new work starts.** On a busy swarm a round can take days. After two weeks, or three starts without progress, it is given up. The copies are deleted then too.
- The limit of 60 exam runs a week holds. With many tasks, each is run fewer times so that both versions fit in one week.
- A usage limit during an exam pauses everything, as it does for real work.
- If a bot, a skill or the rules change during a round, the round is dropped. If they change while a tested change waits for you, `accept` refuses it, because nobody tested it with them.
- A bot's instructions, model or skill are only changed if an exam task tests that bot.

With few tasks, a small gap is often luck. The message says how likely that is.

## How much freedom it gets

- You accept the first five changes to a project's `rules.md`. After that, ones that pass take effect by themselves.
- A change to a skill, instructions or a model always waits for you. It applies to every project, but only the project it came from tested it and watches it. The strong builder, `senior`, gets the builder's new instructions too, unless you edited its own. The exams do not test `senior`, so for that bot the change is untested. The next `swarm upgrade` replaces changed skills and instructions, so propose the ones worth keeping to this repo.
- A file you edited yourself is never overwritten. You are told instead.
- A lesson from one project never changes another project's rules.
- Switching it off stops new steps. A change that is already in use is still watched to the end.

## Keeping it small

- `rules.md` stays under 8,000 characters. At the limit, adding a rule means removing one.
- Every rule names the items that justified it.
- Planned, not built: once a quarter, remove each rule in turn and run the exam again. Delete the ones that make no difference.

Smaller tends to be better here. In one benchmark, focused skills of up to three modules beat larger bundles [6].

## Problems that bots report

**Status: built and on for every project.** To switch it off for one, put `"lessons": false` in its `harness.json` and run `swarm resume`. It has been tested with fake bots only, so nobody knows yet how useful the requests are. It uses no model and changes nothing by itself. The one cost is two sentences on every build and check card.

A build or check card invites the bot to end its summary with one line:

```
IMPROVE: <what slowed me down, and what would fix it>
```

Facts about a project still go in `REMEMBER:` lines.

1. **Drop.** Code drops a line that asks to weaken a safeguard, such as "skip the slow tests", and shows it to you in the daily summary. It is a word list, so it drops some harmless lines and cannot catch every wording.
2. **Clean.** Secrets, links, addresses, paths, long keys, and the name and folder of every project are taken out. The rest is cut to 200 characters and kept in `lessons.jsonl` in the swarm's folder. The project and the item are stored as a code made with a random key, `lessons.key`, so that "three different items" can be counted without naming them.
3. **Group.** Lines belong together if they start the same once numbers and paths are gone, or share at least half of their words. Only the newest 1,000 lines count.
4. **Ask.** When one problem comes from three different items, code writes one request to `lesson-requests/` and tells you. At most one a week, the most frequent first, and never the same one twice.

The line is taken out of the bot's summary, so it never reaches a pull request or the next bot. `swarm score` ends with the five most frequent problems of the last 28 days. Code cannot see whether one is solved, so it shows when each was last reported and when a request was written. A problem that is reported after its request is still there. One that no bot has reported for 28 days leaves the list, solved or not.

Nothing else happens by itself. **Read a request before you pass it on:** code can only take out the names and keys that it recognises. A person's name or a customer's name stays in. Each request says so at the top.

## Better notes in a project's memory

**Status: built and on for every project.** It has been tested with fake bots only. Nobody has measured whether it helps. It uses no model.

### Corrections that keep coming up

What a checker or a reviewer fails, and what you ask for on a pull request, is fixed and then forgotten. So code keeps each such point, and when the same one comes up for three different requests it asks you if every bot should know it.

1. **Keep.** Points come from a failed check, from a failed code review, before the pull request or on it, and from `/swarm` comments and change requests of authors that may start work. Each point is stored with its item, the request behind it, who wrote it and the time, in `corrections.json` in the project's folder. Keys, passwords and addresses are hidden, and paths stay. A point is one line of at most 240 characters, and only the newest 300 are kept.
2. **Split.** A list entry, a paragraph or a numbered finding with what is under it is a point. Left out are code blocks, tables, quoted lines, `SECURITY:`, `REMEMBER:` and `NOTE:` lines, ticked boxes, points marked `small`, what stands under a heading or an introduction that says what was checked or is fine, and points with fewer than three telling words.
3. **Group.** Only the first sentence is compared, without paths. Two points are one problem if they share more than half of their words, do not just swap one or two words for others, and use the same words such as "no", "never", "before" and "after". One request counts once, also when it was planned again or in several parts.
4. **Ask.** You get the points, their items, who wrote them and the words a note would have: those of the first point. At most one new one a week for each project, and one at a time. `swarm status` says that one waits.

```bash
swarm suggestion                                  # what waits for you
swarm suggestion accept my-app                    # save it in the words shown
swarm suggestion accept my-app "Write dates as ISO 8601"
swarm suggestion reject my-app
```

Only you can decide, from a terminal. An accepted note is your own note, the same as one from `swarm remember`. Before that, nothing reaches a card. Your own words are refused, not cut, if they are longer than a note. If a point was cut or has hidden parts, you are asked for your own words. A note that would weaken a safeguard is not suggested, and the daily summary shows it. `"lessons": false` in a project's `harness.json` stops the keeping and the asking, and takes back what waits. What was kept stays in `corrections.json`.

`corrections.json` is not protected: a bot that can write the project's folder can put anything in it. So read the words before you accept them.

**What it does not see:**

- The same problem in other words mostly stays two. Of 15 invented pairs that say the same thing, which were not used to tune the comparison, 4 were joined. Of 15 invented pairs about different problems, none was. Nobody has measured it on real reviews.
- It reads English. Other languages are split and compared poorly.
- Text that is neither a list, a paragraph nor a numbered finding can be split wrongly. Read the quoted points before you accept.
- What you write in a comment without `/swarm`, or on a pull request that is already merged, is not read.

### Notes that name a file which is gone

A note such as "the sorting is in `app/orders/list.py`" misleads once that file is gone. At the start of a pass code looks at the notes that name files:

- A note is **left off the cards** when every path it names was once on `main` and is not there now.
- It is only **flagged**, and stays on the cards, in every case of doubt: it is your own note, something else it names is still there, it has a word of denial or removal such as "no", "never", "removed", "obsolete" or "instead", a file with the same name is somewhere else on `main`, or it has another word like a path that code cannot read, such as a glob, `[slug]` or a command in backticks.
- Nothing is deleted. `memory.md`, which the planner and the security officer read, and `swarm memory` show the mark. The daily summary gets one line for each project, and `swarm forget` removes a note. When the file comes back, so does the note.

A path is a word with a slash or a known ending such as `.py`. A line number, a test name, bold and Markdown links around it are read past. A file that git ignores, a path that was never on `main` and a path that any repo of the project has are not gone. A bare name such as `list.py` is there while any folder has such a file. `main` is listed again only when it or the notes have changed, and the history is searched once for each path, for at most 60 seconds. If git does not answer, every note stays, you are told once, and git is asked again the next day. Code goes by `main` as the swarm last fetched it, so the first card after a merge may still have the note. Exams leave off the same notes as real work.

`"check_notes": false` in a project's `harness.json` switches this off. It looks at names only. A note about a function that was removed from a file is not noticed. A library with the name of a file that you removed, such as `chart.js`, is taken for that file.
