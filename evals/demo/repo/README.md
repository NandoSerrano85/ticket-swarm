# Toolshed

A small lending shed for a street: members borrow tools for 14 days. It needs Python 3.9 or newer and nothing else.

```bash
python3 -m toolshed add Ladder 4500          # the price in cents
python3 -m toolshed lend Ladder Ann
python3 -m toolshed list
python3 -m toolshed mine Ann                 # what one member has
python3 -m toolshed late
python3 -m toolshed back Ladder              # says what the late fee is
python3 -m toolshed report
```

`--file` names the data file, `shed.json` by default. `--today 2030-01-15` sets the day, for tests.

A command that the shed refuses prints why on stderr, ends with exit code 1 and changes nothing.

Money is always whole cents. Tests: `python3 -m unittest discover -s tests`.
