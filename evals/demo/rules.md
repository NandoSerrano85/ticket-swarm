# demo rules

The repo's `README.md` says what the app does and what "refused" means.

**Stack:** Python 3.9 and newer, standard library only.

**Tests:** `python3 -m unittest discover -s tests`. Use `Case` in `tests/helper.py`: it runs the real command.

**Money:** whole cents everywhere. Only `toolshed/fees.py` turns cents into dollars for people.
