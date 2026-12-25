from hall import access, bookings, summary
from tests.helper import TODAY, Case


class Month(Case):
    def setUp(self):
        super().setUp()
        for token, room, day in (
            ("ben", 2, "2030-02-01"),
            ("cem", 2, "2030-02-28"),
            ("ben", 1, "2030-02-10"),
            ("ben", 2, "2030-03-01"),
            ("sue", 3, "2030-02-01"),
        ):
            bookings.book(self.con, token, room, day, today=TODAY)

    def test_the_numbers(self):
        self.assertEqual(summary.month(self.con, "ann", "2030-02"), [("Attic", 1), ("Bar", 2)])

    def test_a_room_without_bookings_is_there_with_0(self):
        self.assertEqual(summary.month(self.con, "ann", "2030-03"), [("Attic", 0), ("Bar", 1)])

    def test_only_the_own_club(self):
        self.assertEqual([x for x, _ in summary.month(self.con, "sue", "2030-02")], ["Boathouse"])
        with self.assertRaises(access.Denied):
            summary.month(self.con, None, "2030-02")
