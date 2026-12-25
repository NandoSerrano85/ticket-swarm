"""The database: opening it and writing safely."""

import sqlite3
from contextlib import contextmanager

TABLES = """
CREATE TABLE IF NOT EXISTS studios(id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS members(
    id INTEGER PRIMARY KEY,
    studio INTEGER NOT NULL REFERENCES studios,
    email TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    admin INTEGER NOT NULL DEFAULT 0,
    password TEXT NOT NULL,
    reset TEXT,
    reset_until INTEGER
);
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, member INTEGER NOT NULL REFERENCES members, until INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS invites(token TEXT PRIMARY KEY, studio INTEGER NOT NULL REFERENCES studios, until INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tries(what TEXT NOT NULL, at INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS pieces(
    id INTEGER PRIMARY KEY,
    studio INTEGER NOT NULL REFERENCES studios,
    member INTEGER NOT NULL REFERENCES members,
    title TEXT NOT NULL,
    glaze TEXT NOT NULL,
    photo TEXT
);
CREATE TABLE IF NOT EXISTS invoices(
    id INTEGER PRIMARY KEY,
    studio INTEGER NOT NULL REFERENCES studios,
    cents INTEGER NOT NULL,
    paid INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY);
"""


def connect(path):
    con = sqlite3.connect(path, isolation_level=None, timeout=5)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(TABLES)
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
