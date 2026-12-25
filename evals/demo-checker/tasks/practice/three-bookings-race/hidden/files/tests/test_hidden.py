from datetime import date

from hall import bookings
from tests.helper import TODAY, Case


class Limit(Case):
    def book(self, token, room, day, today=TODAY):
        return bookings.book(self.con, token, room, day, today=today)

    def count(self):
        return self.all("SELECT count(*) FROM bookings WHERE member = 2")[0][0]

    def test_three_and_not_four(self):
        for day in ("2030-01-01", "2030-02-01", "2030-02-02"):
            self.book("ben", 1, day)
        with self.assertRaises(bookings.Refused):
            self.book("ben", 1, "2030-02-03")
        self.assertEqual(self.count(), 3)
        self.book("cem", 1, "2030-02-03")

    def test_after_a_cancelled_one_there_is_place_again(self):
        x = [self.book("ben", 1, f"2030-02-0{n}") for n in (1, 2, 3)]
        bookings.cancel(self.con, "ben", x[0])
        self.book("ben", 1, "2030-02-04")

    def test_days_that_are_over_do_not_count(self):
        for n in (1, 2, 3):
            self.book("ben", 1, f"2030-02-0{n}")
        self.book("ben", 1, "2030-02-05", today=date(2030, 2, 2))
        self.assertEqual(self.count(), 4)

    def test_two_requests_at_the_same_moment(self):
        for day in ("2030-02-01", "2030-02-02"):
            self.book("ben", 1, day)
        other, todo = self.connect(), ["2030-02-03"]
        other.execute("PRAGMA busy_timeout = 0")

        def meanwhile(sql):  # the other request comes just before this one starts to write
            if sql.startswith("BEGIN") and todo:
                bookings.book(other, "ben", 2, todo.pop(), today=TODAY)

        self.con.set_trace_callback(meanwhile)
        with self.assertRaises(bookings.Refused):
            self.book("ben", 1, "2030-02-04")
        self.assertEqual((self.count(), todo), (3, []))
