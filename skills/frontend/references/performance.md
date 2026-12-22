# Performance

Measured on a phone with a slow processor and network. Real users decide the final score; the check here catches regressions.

| Measure | Good |
|---|---|
| Largest Contentful Paint | 2.5 s or less |
| Interaction to Next Paint | 200 ms or less |
| Cumulative Layout Shift | 0.1 or less |

## Loading
- The main image or heading is in the first HTML. The main image uses `fetchpriority="high"` and is never lazy. Images below the fold use `loading="lazy"`.
- Every image, video, embed and ad slot has `width` and `height` or `aspect-ratio`.
- Serve AVIF or WebP at the size shown, with `srcset` and `sizes`.
- Fonts: two families and four files at most, WOFF2, subset, self-hosted, `font-display: swap`, with a fallback adjusted to the same size so text does not jump.
- No chain of requests before the first content. Start data loading on the server, or in parallel.

## Script
- Ask first whether HTML and CSS can do it: `details`, `dialog`, `popover`, `:has()`, scroll snap, view transitions.
- Interactive parts are small islands. A page that only shows content ships no framework code if the stack allows it.
- Load heavy things, such as charts, editors and maps, when they are needed.
- A new package needs a reason and its size in the summary.

## Responding
- Every tap shows something within 100 ms: a pressed state, a disabled button with "Saving…", or the result itself.
- Update the screen first when the action almost always works, and undo it clearly if it fails.
- Break up work longer than 50 ms. Debounce search, never typing.
- Lists over 100 rows are paged or virtualised. Keep a paged fallback for keyboard and screen reader users.
- Animate only `transform` and `opacity`. 150 to 250 ms for small changes.

## Waiting
- Under 1 s: nothing. 1 to 3 s: a skeleton shaped like the real content. Longer: say what is happening.
- Never block the whole page for one part of it.
