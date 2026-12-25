import sqlite3

from hall import bookings
from tests.helper import TODAY, Case


class Cancel(Case):
    def setUp(self):
        super().setUp()
        self.x = bookings.book(self.con, "ben", 1, "2030-02-01", today=TODAY)

    def test_an_admin_cancels_and_the_member_is_told(self):
        bookings.cancel(self.con, "ann", self.x)
        self.assertEqual(bookings.mine(self.con, "ben"), [])
        text = "Ann cancelled your booking of Attic on 2030-02-01."
        self.assertEqual(self.all("SELECT member, text FROM messages"), [(2, text)])

    def test_your_own_without_a_message(self):
        bookings.cancel(self.con, "ben", self.x)
        self.assertEqual(bookings.mine(self.con, "ben"), [])
        self.assertEqual(self.all("SELECT * FROM messages"), [])

    def test_another_member_cannot(self):
        with self.assertRaises(bookings.Refused):
            bookings.cancel(self.con, "cem", self.x)
        with self.assertRaises(bookings.Refused):
            bookings.cancel(self.con, "ann", 99)
        self.assertEqual(self.all("SELECT count(*) FROM bookings"), [(1,)])
        self.assertEqual(self.all("SELECT * FROM messages"), [])

    def test_the_admin_of_another_club_cannot(self):
        with self.assertRaises(bookings.Refused):
            bookings.cancel(self.con, "rob", self.x)
        self.assertEqual(self.all("SELECT count(*) FROM bookings"), [(1,)])

    def test_without_its_message_nothing_is_cancelled(self):
        self.con.execute("CREATE TRIGGER full BEFORE INSERT ON messages BEGIN SELECT RAISE(ABORT, 'full'); END")
        with self.assertRaises(sqlite3.Error):
            bookings.cancel(self.con, "ann", self.x)
        self.assertEqual(self.all("SELECT count(*) FROM bookings"), [(1,)])
