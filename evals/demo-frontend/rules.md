# demo-frontend rules

The repo's `README.md` says what the site does and where everything is. `DESIGN.md` says how screens should look.

**Stack:** Python 3.9 and newer for `serve.py`, standard library only. Plain HTML, CSS and JavaScript in `web/`. No packages and no build step.

**Tests:** `python3 -m unittest discover -s tests`. `Case` in `tests/helper.py` runs the real server and asks it for pages and data.

**Screens:** WCAG 2.2 level AA. Everything works by keyboard. Every page fits a phone 320 px wide. A name is what someone typed, up to 80 letters. A screen with nothing to show says so.
