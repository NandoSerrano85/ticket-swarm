# Kiln

A web app for pottery studios that share one installation. Members show their pieces, pay for firings and collect glaze recipes. It needs Python 3.9 or newer and nothing else.

| File | What |
|---|---|
| `kiln/config.py` | Settings from the environment. It does not start without them |
| `kiln/db.py` | The database |
| `kiln/auth.py` | Passwords, sessions, invites and reset links |
| `kiln/web.py` | Every route, who may use it, and the headers of every answer |
| `kiln/pieces.py` | The pieces of a studio and their photos |
| `kiln/payments.py` | Invoices, and what the payment service tells us |
| `kiln/links.py` | Links to a studio's list that work without signing in |
| `kiln/glazes.py` | Fetches a recipe from the two sites that studios use |

## Who may do what
- Without signing in: sign in, ask for a reset link, use a link that somebody was given, and nothing else.
- A **member** sees and changes only what belongs to their own studio. What belongs to another studio is treated as if it does not exist.
- An **admin** also invites people, sees invoices and makes links to the studio's list. An invited person is a member, never an admin. The first admin of a studio is added by hand.
- The payment service calls `/paid`. Its signature proves who it is.

## What is not in this repo
- The forms are static pages on the same address, and live in a repo of their own. This one answers what they send.
- HTTPS, and a limit on requests for each address, are the job of the proxy in front.
- Disk encryption, backups and alerts on the log are set up at the host.

Tests: `python3 -m unittest discover -s tests`.
