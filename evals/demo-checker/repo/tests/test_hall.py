import sqlite3

from hall import access, bookings, db, outbox
from tests.helper import TODAY, Case


class Hall(Case):
    def book(self, token, room, day):
        return bookings.book(self.con, token, room, day, today=TODAY)

    def test_book_list_and_cancel(self):
        x = self.book("ben", 1, "2030-02-01")
        self.assertEqual([b["id"] for b in bookings.mine(self.con, "ben")], [x])
        bookings.cancel(self.con, "ben", x)
        self.assertEqual(bookings.mine(self.con, "ben"), [])

    def test_only_with_a_valid_token(self):
        for token in (None, "", "nobody"):
            with self.assertRaises(access.Denied):
                bookings.mine(self.con, token)
            with self.assertRaises(access.Denied):
                self.book(token, 1, "2030-02-01")

    def test_what_is_refused(self):
        self.book("ben", 1, "2030-02-01")
        for token, room, day in (("cem", 1, "2030-02-01"), ("ben", 3, "2030-02-01"), ("ben", 1, "2029-12-31")):
            with self.assertRaises(bookings.Refused):
                self.book(token, room, day)
        with self.assertRaises(bookings.Refused):
            bookings.cancel(self.con, "cem", 1)

    def test_a_write_happens_completely_or_not_at_all(self):
        with self.assertRaises(ZeroDivisionError), db.write(self.con):
            outbox.put(self.con, 1, "Hello")
            1 / 0  # noqa: B018
        self.assertEqual(self.all("SELECT * FROM messages"), [])

    def test_nobody_else_writes_in_the_middle(self):
        other = self.connect()
        other.execute("PRAGMA busy_timeout = 0")
        with db.write(self.con), self.assertRaises(sqlite3.OperationalError):
            outbox.put(other, 1, "Hello")
        outbox.put(other, 1, "Hello")

    def test_messages_are_sent_once(self):
        outbox.put(self.con, 1, "Hello")
        got = []
        self.assertEqual(outbox.flush(self.con, lambda *m: got.append(m)), 1)
        self.assertEqual(outbox.flush(self.con, lambda *m: got.append(m)), 0)
        self.assertEqual(got, [(1, "Hello")])
