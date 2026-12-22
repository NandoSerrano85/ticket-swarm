# Frontend work

How the swarm builds screens that people can use, that load fast, that fit phone, tablet and desktop, and that look designed for one product.

A skill alone is not enough: a bot can skip an instruction. So there are four layers, and each catches what the one before cannot.

| Layer | What it does | Who |
|---|---|---|
| Design brief | Records the choices that make this product look like itself | the planner drafts it once, you may edit it |
| [`frontend`](../skills/frontend/SKILL.md) skill | Order of work, and the bar for accessibility, speed, screens and design | builder |
| Browser check | Opens the pages and rejects what it can measure | code (`ui-check.mjs`) |
| [`frontend-review`](../skills/frontend-review/SKILL.md) skill | Keyboard, reading order, hard content, comparison with the brief | checker |

Any change to a screen goes to the checker, however small.

## What the browser check rejects

Every page is opened at 360, 768 and 1440 px.

| Area | Rejected when |
|---|---|
| Accessibility | axe-core finds a WCAG 2.0, 2.1 or 2.2 failure at level A or AA |
| Keyboard | focus cannot be seen, is covered by something, or gets stuck |
| Screens | the page scrolls sideways at any size, or at 320 px |
| Speed | on a slow phone, main content takes over 2.5 s, layout shift is over 0.1, scripts block for over 200 ms, or over 300 KB of script is sent |
| Errors | the page does not answer, or a script fails |

The slow phone is a 4x slower processor on a slow connection, and the middle of three runs counts. These are lab numbers. They catch mistakes early, but only measurements from real visitors show what people get.

The card gives the builder and the checker the path of their guide, so they need no extra Hermes tool to load it.

It also saves a screenshot of every page at every size, and lists fonts, text sizes, colours, corners and gradients. Those are facts for the checker, never a reason to reject by themselves.

A builder can run the same check with `swarm ui <project> <item>`. The check and its limits sit outside the worktree and are sealed, so a builder cannot change them.

## Turn it on

Add this to the project's `harness.json`, or to one repo in `repos`. Without it nothing changes.

```json
"frontend": {
  "paths": ["web"],
  "design": "web/DESIGN.md",
  "modules": "web",
  "build": "pnpm -C web build",
  "start": "pnpm -C web start --port {port}",
  "pages": ["/", {"path": "/orders", "name": "delete dialog", "steps": [{"click": "text=Delete"}]}]
}
```

| Setting | Meaning |
|---|---|
| `paths` | what counts as interface. A change here gets the skills and the check |
| `design` | the design brief. Default `DESIGN.md` |
| `modules` | folder whose `node_modules` holds `playwright` and `axe-core` |
| `build`, `start` | how to run the real build. `{port}` is filled in. They run without secrets |
| `pages` | what to open on every change. Work items can add their own |
| `budget` | changes the limits: `lcp_ms`, `cls`, `blocking_ms`, `js_kb` |
| `strict` | `false` reports problems to the checker instead of rejecting. For an app that already has problems |
| `browser` | path to Chrome, if Playwright's own is not installed |
| `minutes`, `wait` | time limit for the check (10 minutes), and for the app to start (120 seconds) |

Then, in the app's repo: `pnpm add -D playwright axe-core && npx playwright install chromium`.

**An app with old problems:** start with `"strict": false`, put the reported problems in as work, and remove the setting when they are fixed. Otherwise every change fails for faults it did not cause.

**Pages behind a login** need a way in that uses test data only, such as a seeded demo mode or a component gallery. The check never signs in with a real account.

## The design brief

Generic-looking screens come from missing decisions, so the decisions are written down first: who uses the product and where, what it should feel like, type, colour, spacing, components, words, and what to avoid. The [template](../skills/frontend/DESIGN.template.md) is short.

If a project has no brief, the planner's first screen item writes one from the existing screens, and other screen work waits for it. **Ten minutes of your own edits here will change the result more than any other setting.** The bots can follow taste. They cannot know yours.

## What this does not promise

- **It aims at WCAG 2.2 AA. It cannot certify it.** Tools find only part of the problems, and a page with no findings can still fail ([why](research.md#frontend-work)). A claim that a site conforms needs people to test it, including people who use screen readers.
- **Conformance covers whole pages, every size and every step of a task.** Pages you did not list are not checked.
- **"Looks designed by a person" is a judgement.** The brief, the skill and the checker push towards it. No test proves it.
- **It is not measured yet.** Nobody has compared the results with and without these skills. The [roadmap](roadmap.md) has the exam that will.

## Test by hand before a launch

- [ ] The main tasks with VoiceOver on a phone and NVDA or VoiceOver on a computer
- [ ] The main tasks by keyboard only
- [ ] 200% zoom, larger system text and high-contrast mode
- [ ] Captions and transcripts for any audio or video
- [ ] A real mid-range phone on mobile data
- [ ] Three to five people from your audience, one of them disabled, each trying one real task
- [ ] Real-visitor speed data after release
