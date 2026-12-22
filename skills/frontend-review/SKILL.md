---
name: frontend-review
description: "Use when checking a finished change to pages, components, styles or forms. How to test accessibility, screen sizes, speed and design, and what counts as a fail."
version: 1.0.0
---
# Frontend review

The automatic check has passed, so its findings are fixed. You test what it cannot see. Open the running page and the screenshots on the card. If the card has screenshots from before the change, compare them: did anything change that nobody asked for? Decide each point under "Look at these by hand".

## Do these
1. **Keyboard only.** Complete the main task with Tab, Shift+Tab, Enter, Space, arrows and Escape. Focus is always visible, never trapped, and returns after a dialog closes.
2. **Without the picture.** Read the accessibility tree in order. Names, roles, states and messages make sense. Error and success messages are announced.
3. **Three sizes.** 360, 768 and 1440 px. Each looks planned for that size. Then try 320 px and 200% zoom. If there is a dark theme, look at that too.
4. **Hard content.** Longest realistic text, no data, one item, many items, an error, a slow answer, no permission.
5. **Taps.** Double-tap the main button. Does it act twice? Does every tap show a response at once?
6. **The brief.** Compare type, colour, spacing, components and words with it, using the measured facts on the card.
7. **First look.** In five seconds, can you tell what this screen is for and what to do next?

## Fail for
- A task that cannot be finished by keyboard or screen reader, or any WCAG 2.2 A or AA criterion you can name and show.
- A missing state that can happen, lost input, or content cut off at any size.
- A clear break from the brief: name the rule and where it is broken.
- A new screen where nothing was decided: three or more of the signs in `frontend/references/design.md`, and no reason in the brief. Name them and give the smallest fix.
- Invented numbers, quotes, logos or placeholder text.

Do not fail for taste. "I would have made it blue" is not a finding.

Finish with your verdict, and add a line `BY HAND:` with what a person should still test, such as a real screen reader.
