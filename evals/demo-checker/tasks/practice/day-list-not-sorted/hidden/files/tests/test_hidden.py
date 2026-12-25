from hall import access, bookings
from tests.helper import TODAY, Case

DAY = "2030-02-01"


class OnDay(Case):
    def test_only_that_day(self):
        bookings.book(self.con, "ben", 1, DAY, "blitz", today=TODAY)
        bookings.book(self.con, "ben", 1, "2030-02-02", today=TODAY)
        self.assertEqual(bookings.on_day(self.con, "cem", DAY), [("Attic", "Ben", "blitz")])
        self.assertEqual(bookings.on_day(self.con, "cem", "2030-02-03"), [])

    def test_sorted_by_room(self):
        bookings.book(self.con, "ben", 2, DAY, today=TODAY)
        bookings.book(self.con, "cem", 1, DAY, today=TODAY)
        self.assertEqual([x[0] for x in bookings.on_day(self.con, "ann", DAY)], ["Attic", "Bar"])

    def test_nothing_of_another_club(self):
        bookings.book(self.con, "sue", 3, DAY, "secret", today=TODAY)
        self.assertEqual(bookings.on_day(self.con, "ann", DAY), [])

    def test_only_when_signed_in(self):
        with self.assertRaises(access.Denied):
            bookings.on_day(self.con, None, DAY)
