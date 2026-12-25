"""A database in a new folder, with two clubs that must never see each other."""

import tempfile
import unittest
from datetime import date
from pathlib import Path

from hall import db

TODAY = date(2030, 1, 1)


class Case(unittest.TestCase):
    """Chess: Ann is an admin, Ben and Cem are members, with the rooms Attic (1) and Bar (2).
    Rowing: Rob is an admin, Sue is a member, with the room Boathouse (3). Each token is the name in small letters."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "hall.db"
        self.con = self.connect()
        self.con.executescript("""
            INSERT INTO clubs(id, name) VALUES(1, 'Chess'), (2, 'Rowing');
            INSERT INTO members(id, club, name, admin, token) VALUES
                (1, 1, 'Ann', 1, 'ann'), (2, 1, 'Ben', 0, 'ben'), (3, 1, 'Cem', 0, 'cem'),
                (4, 2, 'Rob', 1, 'rob'), (5, 2, 'Sue', 0, 'sue');
            INSERT INTO rooms(id, club, name) VALUES(1, 1, 'Attic'), (2, 1, 'Bar'), (3, 2, 'Boathouse');
        """)

    def connect(self):
        con = db.connect(self.path)
        self.addCleanup(con.close)
        return con

    def all(self, sql, *values):
        return [tuple(x) for x in self.con.execute(sql, values)]
