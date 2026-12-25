# Hall

Room bookings for several clubs that share one database. It needs Python 3.9 or newer and nothing else.

| File | What |
|---|---|
| `hall/db.py` | Opens the database, brings its tables up to date, and writes safely |
| `hall/access.py` | Who is signed in, and what they may do |
| `hall/bookings.py` | Book a room, cancel, list your own |
| `hall/outbox.py` | Messages to members, kept until they are sent |

## Rules
- Every function that a person can reach takes a `token`. Without a valid one it raises `Denied`.
- **A club never sees or changes anything of another club.** What belongs to another club is treated as if it does not exist.
- When something cannot be done, it raises `Refused` with a text for the member, and nothing is changed. A problem is never hidden.
- Work that reads and then writes goes in one `db.write(con)`. It locks the database, so two people cannot both get the last place.
- Tables change only through a new step at the end of `STEPS` in `hall/db.py`. A step that was released is never edited, because databases that ran it do not run it again. A step must work on a database that is full of data, and lose none of it.
- Days are text such as `2030-01-31`.

Tests: `python3 -m unittest discover -s tests`.
