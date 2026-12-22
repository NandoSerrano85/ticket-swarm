# my-app rules

The repo's `AGENTS.md` wins over this file.

**Stack:** Python 3.12, Flask, Postgres.

**Tests while working:** `make test-fast`. Database code gets a test against real Postgres, never a mock.

**Boundaries:** only `app/db.py` talks to the database. Validate all outside input in `app/forms.py`.

**Commits:** `<id>: <imperative summary>`.

**Skip, with a reason:** anything that needs a password, a payment or a production change.
