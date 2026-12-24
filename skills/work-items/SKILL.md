---
name: work-items
description: "Use when planning work for the swarm. The format of a work item, how to split work, and how to check the plan."
version: 1.0.0
---
# Work items

Write one file per item: `~/.hermes/swarm/projects/<project>/items/<id>.json`. Use the ticket's own id (`APP-853`), or a short slug.

```json
{
  "goal": "Customers can save an item to their account",
  "proof": "pnpm exec vitest run --project unit packages/core/saved",
  "area": ["packages/core/saved", "apps/web/app/saved"],
  "blocked_by": ["APP-101"],
  "size": "S",
  "priority": 1,
  "issue": "853",
  "notes": "Decision: saved items live in saved_items, one row per customer and item."
}
```

The first five fields are required. In a project with several repos, `"repo"` is required too, with the name from `harness.json`. Paths in `area` start at that repo's root, and `blocked_by` may name items in another repo.

- **goal:** one sentence saying what is true when it is done.
- **proof:** one command that fails today and exits 0 when the goal is met. Name the test file the builder must add. If you cannot write a proof, the item is not ready. Code runs it again with the change taken out, and rejects the work if it still passes.
- **area:** the only paths the builder may change, tests included. Items with overlapping areas never run together, so keep them narrow.
- **blocked_by:** ids of other item files whose code must be merged first. Leave out anything already merged.
- **size:** `S` is under half a day of human work. `M` is up to a day and always gets the checker. Split anything larger.

- **refactor** (optional): `true` when behaviour must stay the same, so the proof passes before and after. Never use it to get round a weak proof.
- **fixes** (optional): ids of merged items whose fault this one repairs, always as a list: `"fixes": ["APP-101"]`. The scoreboard counts them, so list only real faults.
- **notes** (optional): decisions, and where to start: files, functions and a test to copy.
- **pages** (optional, only for screens): what the browser check should open besides the project's usual pages. Give a path, or a path with steps that reach a state: `["/orders", {"path": "/orders", "name": "delete dialog", "steps": [{"click": "text=Delete"}]}]`. Steps are `click`, `fill` (`["#email", "a@example.com"]`), `press` and `wait`. The page must open without a real account or real data. A screen that no page names is not checked, so list every one the item adds or changes, and each state worth seeing.

Never change an item once it has been planned; it will stop. For a follow-up, write a new item with a new id.
