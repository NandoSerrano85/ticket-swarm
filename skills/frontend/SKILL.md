---
name: frontend
description: "Use when an item changes what people see or touch: pages, components, styles, forms, emails or charts. Sets the bar for accessibility, speed, screen sizes and design."
version: 1.0.0
---
# Frontend

Code checks part of this after you finish, and the checker looks at the result on three screens. Meet it the first time.

## Order of work
1. **Read the design brief** named on the card, then the two or three existing screens closest to this one. Reuse their components, spacing and words. A new pattern needs a reason.
2. **Name the job.** Write one sentence: who is on this screen, what they came to do, and what they do next. The screen's main action serves that sentence. Everything else is quieter.
3. **List the states** before building: loading, empty, error, partial, full, very long content, no permission. Build all that can happen.
4. **Build from the small screen up.** Semantic HTML first, then layout, then style, then behaviour.
5. **Run the check on the card and open its screenshots.** Look at each one as someone who has never seen the product. Fix what you see, not only what the check reports. Go through its "Look at these by hand" list: fix each one, or say in your summary why it is right.

Read the reference you need, not all three:
- `references/accessibility.md`: any control, form, dialog, menu, table, image or message
- `references/performance.md`: any image, font, script, list, animation or data loading
- `references/design.md`: any new screen, or a visible change to an old one

## Must be true
**Everyone can use it**
- WCAG 2.2 level AA. Native elements before ARIA.
- Everything works by keyboard, in a sensible order, with focus you can see.
- Text contrast is at least 4.5:1, or 3:1 for large text, icons and control edges.
- Every input has a visible label. Errors say what is wrong and how to fix it, next to the field.
- Anything that can be clicked is a `button` or a link, never a `div` with a click handler.
- If the product has a dark theme, all of this holds there too.
- Nothing depends on colour, hover, dragging or sound alone.

**It works on phone, tablet and desktop**
- Check 360, 768 and 1440 px wide. Nothing scrolls sideways at 320 px except wide things like data tables and maps, inside their own scroll area.
- Each size gets a layout meant for it. A phone layout is not the desktop squeezed, and a desktop layout is not the phone stretched.
- Touch targets are 44 px where you can, and never under 24 px.
- Content decides breakpoints, not device names. Prefer container queries for components.

**It is fast**
- Main content within 2.5 s on a mid-range phone, no visible jumps, and a response to every tap within 200 ms.
- Ship less script. Render on the server what does not need to be interactive.

**It looks designed for this product**
- Follow the brief. If the brief is silent, choose something that belongs to this product's subject and say why in your summary.
- Use real or realistic content. Never lorem ipsum, invented statistics, fake logos or fake quotes.

## Finish
In your summary, list the states you built, what you saw in the screenshots at each size, and anything a person should still test by hand.
