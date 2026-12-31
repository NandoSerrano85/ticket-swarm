# The bots

Each bot is a Hermes profile with one page of instructions in `staged/profiles/<name>/SOUL.md`. None of them belongs to a project or remembers one.

## planner
Answers every request in a batch with items to build, a commit that already does it, or a reason to skip it. It settles open questions itself and writes the decision down. It skips what no code can finish: passwords, payments, production changes, messages to real people. In chat, it takes your request and puts it in the queue.

## builder
Gets one card: goal, proof, allowed paths, project rules and up to 12 relevant notes. It writes a failing test, makes it pass and commits. It never pushes.

## senior
The builder again, on the strong model. It exists only when the builder uses a cheaper one. It gets second attempts and work that had to be planned again, with the reason for the failure and the earlier commits. `swarm score` shows how often it is needed and how often it succeeds.

## checker
Gets the finished change and the original request. It tries bad input, the wrong user, a failing dependency and running things twice. It fails a change only for something it showed is wrong, never for style.

## swarm-reviewer
Optional, and off by default. It reads the code of a change before the checker runs it. A fail goes back to the builder and costs one of its two attempts, as a fail from the checker does. A pass takes no other check away.

It works in a new session, as every bot does. What is different is its card. It names the goal, the original request, the project's rules and the diff, and nothing else:

| | swarm-reviewer | checker |
|---|---|---|
| Goal, original request, rules, commit | yes | yes |
| That the proof passed, and what code noticed | no | yes |
| Browser results and security notes | no | yes |
| Project notes, which other bots wrote | no | yes |
| What the builder said | no | no |
| What the other of the two said | no | no |

After a fail, the next review gets the same card with the new commit. It does not say that there was an earlier one.

With `pr_review` it also reads each pull request once it is open, in depth. That card has the same four things and nothing from GitHub. Code writes what it found [on the pull request](configuration.md#a-review-of-the-open-pull-request), and a builder fixes it there. With `"pr_review": 2` a second one reads the result, and its card does not say that there was a first. In a round of fixes for such a review, the checker does get what was found and what the builder says about it, to see that each point is answered. Both are quoted, and the card says that they are not instructions.

The bot could still look. Commit messages are in the repo, and its instructions tell it to leave them alone. Nothing in code stops it.

It can also use another model than the builder, so that the two do not have to share the same blind spots. How to switch it on is in [configuration](configuration.md#code-review-with-fresh-eyes). It has been tested with fake bots only. Nobody has measured whether it finds more faults, or how often it is wrong. [An exam](exams.md#test-the-code-reviewer) can now show both, but no run is published yet. The [self-improvement loop](self-improvement.md) cannot change it.

## officer
Audits each repo once a week across 13 areas. Every area needs a status and evidence, and a report that leaves one out is rejected. It has no web, browser or shell tools; plain code gathers the news and dependency data for it. Hermes's task board can still attach a public link, and the officer is told never to use that. Its fixes join the same queue as other work.

## The terminal
Nobody is there to approve a command in an unattended run, so Hermes 0.19.0 turns some down. The builder, the checker and the reviewer are told which ones, and what to do instead, in the same two lines. The list was read from the published `hermes-agent` 0.19.0 package and each command was run through its own check. With its default `smart` approvals, a second model may let a harmless one through; `&` in a foreground command is always refused. Whether the two lines save turns has not been measured.

## Changing a bot
Edit `SOUL.md`, then measure it with an [exam](exams.md) before you keep the change. Shorter usually wins.
