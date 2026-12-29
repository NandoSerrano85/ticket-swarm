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
| Errors | the page does not answer, a script fails, or one of the site's own scripts, styles, images or fonts is missing |
| Wrong page | the page sent the check to a sign-in screen instead |

The slow phone is a 4x slower processor on a slow connection, and the middle of three runs counts. Content that arrives late, such as data the page fetches, counts as main content. These are lab numbers. They catch mistakes early, but only measurements from real visitors show what people get.

**A page that is over a time limit is measured a second time.** The lower of the two figures counts, for main content and for blocking each. The check says when it did this, with the figures of the first time. The reason is the slow processor. Chrome makes it by keeping the tab's own processor busy most of the time, so a tab that has to share its processor stalls ([source](research.md#frontend-work)). That only ever adds time. It was measured on GitHub's macOS runner, which reported three cores, while four checks ran at once, on a page with 1 KB of script that blocks for 0 ms:

| | Runs | With a stall of over 50 ms | Blocked for over 200 ms |
|---|---|---|---|
| Slowed down four times | 623 | 148 | 15 |
| Not slowed down | 267 | 2 | 0 |

The worst run was blocked for 996 ms. One measure is the middle of three runs, so two bad runs out of three send a good page back. That happened in 2 of 30 runs of the test that proves the [checker's exam on screens](exams.md#test-the-checker-on-screens).

With the second measure, that test ran 20 more times on the same kind of runner and passed each time. Twenty passes alone could be luck. So the same page was measured 940 times beside those runs: 2 measures were over the limit, and the measure straight after each was not.

What this costs, and what is not known:

- **A page that is over a limit only some of the time gets through more often than before.** A page that is over the same limit both times is rejected as before. A page that is over one limit the first time and another the second time passes.
- **A page that is over a limit takes twice as long to measure.** So there is no second measure once half of the check's `minutes` are used, and the check says so.
- **Only blocking was measured.** Main content gets the same rule because a stall delays it too, but no page here came near that limit, so nobody saw it happen.
- **The lower figure is not always the truer one.** A run reads too low when late content or a script fails to arrive. The middle of three runs guards against one such run, not against two.
- **Not measured:** more load than four checks on three cores, and real work on your computer, where bots run tests beside the check.

## What it points out

Some faults are only likely, so the check never rejects them. It lists them for the builder and the checker to look at:

- something looks clickable but cannot be reached by keyboard
- content is cut off at the side
- text is too faint when the system asks for a dark theme
- placeholder text, or movement that ignores the "less motion" setting
- an error in the browser console, or a redirect to another page

It also saves a screenshot of every page at every size, and lists fonts, text sizes, colours, corners and gradients. Those are facts for the checker, never a reason to reject by themselves.

A builder can run the same check with `swarm ui <project> <item>`. The check and its limits sit outside the worktree and are sealed, so a builder cannot change them. In an [exam](exams.md#test-the-screens) the card gives `swarm ui <project> --at <folder>` instead, which opens only that exam's own work folder.

## When it runs

You turn nothing on. Code decides from the work itself:

| When | What code looks at | What happens |
|---|---|---|
| A builder starts | whether the paths the item may change hold screens, or are a new folder in an app | the card points to the `frontend` skill, for the builder to use if the change is one people see |
| The builder is done | whether a changed file is a page, component or style (`.css`, `.scss`, `.less`, `.html`, `.jsx`, `.tsx`, `.vue`, `.svelte`, `.astro`), not counting tests | the browser check runs, and the checker gets the `frontend-review` skill |

Work with no screens gets none of this and spends no tokens on it. Screens written in plain `.js` or `.ts` files are not recognised, unless you list their folder in `paths` below.

**How the app is run.** Code reads each `package.json` on main and knows Next.js, Vite, Astro and SvelteKit. It calls the framework's own build and serve programs, never the project's scripts, because a script may also migrate a database or deploy. In a repo with several apps it takes the one the change is in.

**What is opened.** The home page, the pages the item names, and the pages whose own file changed. For example, `app/orders/page.tsx` is `/orders`. An address with a blank in it, such as `/orders/[id]`, needs the item to give an example.

**What sends work back.** Only problems the change caused or made worse. When the check finds something, code takes the change out, runs the check again and compares. This takes about twice as long, and only when there are problems. The checker sees the rest, with screenshots from before and after. If a change fixes one fault and adds another of the same kind on the same page, the count is the same and the new one is not noticed.

**When it cannot run.** Some apps need a database or settings that a bot does not have. If the app does not run without the change either, the work goes on and the checker tests the screens by hand. The pull request says so. Code tries again a day later. A page that needs signing in, or that answers with an error, goes to the checker too.

**The browser.** The check uses the project's own `playwright` and `axe-core` when they are there. Otherwise the swarm downloads fixed versions once, with Chromium, into its own `ui-tools` folder. Your project is not changed. Without Node or a network, the checker tests by hand.

## Change what it does

You only need this for an app that code cannot start, or to be stricter. Put it in the project's `harness.json`, or in one repo in `repos`. It replaces everything code found. `"frontend": false` turns it all off.

```json
"frontend": {
  "paths": ["web"],
  "design": "web/DESIGN.md",
  "modules": "web",
  "build": "pnpm -C web build",
  "start": "pnpm -C web start --port {port}",
  "pages": ["/", {"path": "/orders", "name": "delete dialog", "steps": [{"click": "text=Delete"}]}],
  "strict": "new"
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
| `strict` | `true` rejects every problem, and is the default here. `"new"` rejects only problems the change caused or made worse. `false` reports problems to the checker instead of rejecting |
| `browser` | path to Chrome, if Playwright's own is not installed |
| `minutes`, `wait` | time limit for the check (10 minutes), and for the app to start (120 seconds) |

With these settings, an app that does not start holds the item until it does, because you said how to start it. If main does not start either, the builder loses no attempt.

**Pages behind a login** need a way in that uses test data only, such as a seeded demo mode or a component gallery. The check never signs in with a real account.

## The design brief

Generic-looking screens come from missing decisions, so the decisions are written down first: who uses the product and where, what it should feel like, type, colour, spacing, components, words, and what to avoid. The [template](../skills/frontend/DESIGN.template.md) is short.

If an app has no brief, the first request that adds or redesigns a screen starts with an item that writes one from the existing screens. Small fixes do not wait for it. **Ten minutes of your own edits here will change the result more than any other setting.** The bots can follow taste. They cannot know yours.

## What this does not promise

- **It aims at WCAG 2.2 AA. It cannot certify it.** Tools find only part of the problems, and a page with no findings can still fail ([why](research.md#frontend-work)). A claim that a site conforms needs people to test it, including people who use screen readers.
- **Conformance covers whole pages, every size and every step of a task.** Pages you did not list are not checked.
- **"Looks designed by a person" is a judgement.** The brief, the skill and the checker push towards it. No test proves it.
- **It is not measured yet.** No bot of this swarm has been compared with and without these skills. The exams that can are built, [one for the builder](exams.md#test-the-screens) and [one for the checker](exams.md#test-the-checker-on-screens), and the rest is on the [roadmap](roadmap.md).

## Test by hand before a launch

- [ ] The main tasks with VoiceOver on a phone and NVDA or VoiceOver on a computer
- [ ] The main tasks by keyboard only
- [ ] 200% zoom, larger system text and high-contrast mode
- [ ] Captions and transcripts for any audio or video
- [ ] A real mid-range phone on mobile data
- [ ] Three to five people from your audience, one of them disabled, each trying one real task
- [ ] Real-visitor speed data after release
