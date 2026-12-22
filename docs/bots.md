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

## officer
Audits each repo once a week across 13 areas. Every area needs a status and evidence, and a report that leaves one out is rejected. It has no web, browser or shell tools; plain code gathers the news and dependency data for it. Hermes's task board can still attach a public link, and the officer is told never to use that. Its fixes join the same queue as other work.

## Changing a bot
Edit `SOUL.md`, then measure it with an [exam](exams.md) before you keep the change. Shorter usually wins.
