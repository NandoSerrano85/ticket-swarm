"""The database: opening it, bringing its tables up to date, and writing safely."""

import sqlite3
from contextlib import contextmanager

STEPS = [
    """
    CREATE TABLE clubs(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
    CREATE TABLE members(
        id INTEGER PRIMARY KEY,
        club INTEGER NOT NULL REFERENCES clubs,
        name TEXT NOT NULL,
        admin INTEGER NOT NULL DEFAULT 0,
        token TEXT UNIQUE
    );
    CREATE TABLE rooms(
        id INTEGER PRIMARY KEY,
        club INTEGER NOT NULL REFERENCES clubs,
        name TEXT NOT NULL,
        UNIQUE(club, name)
    );
    CREATE TABLE bookings(
        id INTEGER PRIMARY KEY,
        room INTEGER NOT NULL REFERENCES rooms,
        member INTEGER NOT NULL REFERENCES members,
        day TEXT NOT NULL,
        note TEXT NOT NULL DEFAULT '',
        UNIQUE(room, day)
    );
    CREATE TABLE messages(
        id INTEGER PRIMARY KEY,
        member INTEGER NOT NULL REFERENCES members,
        text TEXT NOT NULL,
        sent INTEGER NOT NULL DEFAULT 0
    );
    """,
]


def connect(path):
    con = sqlite3.connect(path, isolation_level=None, timeout=5)
    con.row_factory = sqlite3.Row
    done = con.execute("PRAGMA user_version").fetchone()[0]
    for n, step in enumerate(STEPS[done:], done + 1):
        try:
            con.executescript(f"BEGIN IMMEDIATE; {step}; PRAGMA user_version = {n}; COMMIT;")
        except sqlite3.Error:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
    con.execute("PRAGMA foreign_keys = ON")  # after the steps, so that a step can build a table anew
    return con


@contextmanager
def write(con):
    """All of it happens or none of it. Nobody else can write from the first line to the last."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
