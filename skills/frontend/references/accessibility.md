# Accessibility

Target: WCAG 2.2 level AA, for whole pages and whole processes, at every screen size.

## Structure
- One `h1`. Headings in order. Landmarks: `header`, `nav`, `main`, `footer`. A skip link when there is navigation before the content.
- `lang` on the page, and a title that names the page first and the product second.
- Lists are lists, tables are tables with `th` and `scope`, and buttons are `button`. A link goes somewhere. A button does something.

## Controls
- A native element beats ARIA. Adding a role promises all of its keyboard behaviour, so build all of it.
- For tabs, menus, comboboxes, dialogs and similar, use the project's tested component. If there is none, follow the matching ARIA Authoring Practices pattern exactly.
- The accessible name contains the visible words. Icon-only buttons have a name.
- Never remove a focus outline without a clearer one in its place. Sticky headers and banners must not cover the focused item.
- Anything done by dragging also has a button or menu that does it.

## Dialogs and changing content
- Opening moves focus in, Escape closes, focus returns to what opened it, and the page behind cannot be reached.
- Use `dialog` with `showModal()` where it fits.
- Messages such as "Saved" or "3 results" are announced with `role="status"`. Urgent errors use `role="alert"`.
- After client-side navigation, update the title and move focus to the new heading.

## Forms
- A label above the field, always visible. Placeholder text is not a label.
- Correct `type`, `autocomplete` and `inputmode`.
- Mark errors with `aria-invalid`, connect the message with `aria-describedby`, and move focus to the first one on submit.
- Keep what the person typed after an error. Never ask for the same thing twice in one process.
- Sign-in allows password managers, paste and passkeys. No puzzles.

## Seeing
- Contrast: 4.5:1 for text, 3:1 for large text, icons, chart marks, focus rings and input borders. Check hover, disabled-looking and error states too.
- Meaning carried by colour also has text, a shape or a pattern.
- Text can grow to 200% and spacing can widen without being cut off. Use `rem`, and avoid fixed heights on anything holding text.
- `alt` says what the image means here. Decorative images have `alt=""`. Charts have a text summary or a table.

## Moving
- Honour `prefers-reduced-motion`: remove travel, keep short fades.
- Nothing flashes more than three times a second. Anything that moves by itself for over five seconds can be paused.

## Tools do not finish the job
Automatic checks find only some problems. By hand:
1. Unplug the mouse and complete the task.
2. Zoom to 200%, then to 400%.
3. Turn on reduced motion and high contrast.
4. Read the page's accessibility tree in order. Does it make sense without the picture?

Say in your summary which of these you did. Never write "fully accessible" or "compliant". Only an audit by people, including people who use assistive technology, can support that.
