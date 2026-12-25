import sqlite3
import tempfile
from pathlib import Path

from hall import access, db, members
from hall.bookings import Refused
from tests.helper import Case

BEFORE = """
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
    PRAGMA user_version = 1;
    INSERT INTO clubs VALUES(1, 'Chess');
    INSERT INTO members VALUES(1, 1, 'Ann', 1, 'ann'), (2, 1, 'Ben', 0, 'ben'), (3, 1, 'Cem', 0, NULL);
    INSERT INTO rooms VALUES(1, 1, 'Attic');
    INSERT INTO bookings VALUES(1, 1, 2, '2030-02-01', 'blitz');
"""


class Phone(Case):
    def phones(self):
        return [x for (x,) in self.all("SELECT phone FROM members ORDER BY id")]

    def test_your_own(self):
        members.set_phone(self.con, "ben", " 555 0100 ")
        self.assertEqual(self.phones(), ["", "555 0100", "", "", ""])
        members.set_phone(self.con, "ben", "")
        self.assertEqual(self.phones(), [""] * 5)

    def test_what_is_refused(self):
        members.set_phone(self.con, "ben", "5" * 20)
        with self.assertRaises(Refused):
            members.set_phone(self.con, "ben", "5" * 21)
        with self.assertRaises(access.Denied):
            members.set_phone(self.con, None, "555 0100")
        self.assertEqual(self.phones()[1], "5" * 20)

    def test_a_database_from_before_keeps_everything(self):
        with tempfile.TemporaryDirectory() as d:
            old = sqlite3.connect(Path(d) / "old.db")
            old.executescript(BEFORE)
            old.close()
            con = db.connect(Path(d) / "old.db")
            try:
                got = [tuple(x) for x in con.execute("SELECT id, club, name, admin, token, phone FROM members")]
                people = [(1, 1, "Ann", 1, "ann", ""), (2, 1, "Ben", 0, "ben", ""), (3, 1, "Cem", 0, None, "")]
                self.assertEqual(got, people)
                self.assertEqual([tuple(x) for x in con.execute("SELECT member, note FROM bookings")], [(2, "blitz")])
                self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(), [])
                with self.assertRaises(sqlite3.IntegrityError):
                    con.execute("INSERT INTO bookings(room, member, day) VALUES(1, 99, '2030-02-02')")
            finally:
                con.close()
