# Design brief: Hollow Lane seed swap

Bots and people follow this for every screen. The newest dated decision wins.

## Who and why
- Who uses it: neighbours of all ages, most on a phone in the garden or at the box by the gate, some on an old laptop.
- What they come to do most: see what seed there is, and reserve a packet.
- How it should feel: plain, warm, unhurried. Never slick, cute or busy.

## Where the look comes from
- A paper seed packet and the label on a jam jar: one colour of ink on cream paper, a ruled line, a typed name.
- From a library card: columns that line up, and nothing decorative.
- Avoid: cards with shadows, gradients, icons used as decoration, emoji, and anything that slides or bounces.

## Tokens
| Kind | Values | Rule |
|---|---|---|
| Type | Georgia for text, Courier New for small labels | Labels are small capitals in Courier New. Everything else is Georgia |
| Colour | paper `#fbf8f1`, ink `#23301f`, quiet `#55614f`, leaf `#2f6b3a`, line `#c9c3b4`, alarm `#a12a1c` | Leaf is for links and the one main action. Alarm is for errors only |
| Space | steps of 0.5rem | One step inside a group, four between groups |
| Corners, borders | 2px corners on controls, none elsewhere. 1px lines, 2px under headings of a table | No shadows |
| Motion | none | |

## Layout
- Phone: one column. Nothing scrolls sideways from 320 px wide.
- Tablet and desktop: the same column, at most 44rem wide, in the middle.
- Density: one thing to a line. Targets are 2.75rem high.

## Components
All in `web/app.css`: the navigation, tables, fields and the one button style. Reuse them before adding a new one.

## Voice
- Say it as a neighbour would. Good: "Put your packets in the box by the gate." Bad: "Please proceed to deposit your items."
- Say what to do next. Good: "No seeds yet. Be the first to offer some." Bad: "No data."
- No exclamation marks.

## Decisions
- 2030-01-04: No pictures of plants. People know what a bean looks like, and photos make the list slow on a phone.
