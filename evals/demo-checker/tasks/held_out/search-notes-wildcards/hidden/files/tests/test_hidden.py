from hall import access, bookings
from tests.helper import TODAY, Case


class Search(Case):
    def setUp(self):
        super().setUp()
        for token, room, day, note in (
            ("ben", 1, "2030-02-03", "Blitz night"),
            ("cem", 2, "2030-02-01", "blitz, 50% off"),
            ("ann", 1, "2030-02-02", "Ann's lesson"),
            ("sue", 3, "2030-02-01", "blitz row"),
        ):
            bookings.book(self.con, token, room, day, note, today=TODAY)

    def find(self, words, token="ann"):
        return [x["note"] for x in bookings.search(self.con, token, words)]

    def test_sorted_by_day_and_without_capitals(self):
        self.assertEqual(self.find("BLITZ"), ["blitz, 50% off", "Blitz night"])
        self.assertEqual(self.find("lesson"), ["Ann's lesson"])
        self.assertEqual(self.find("rowing"), [])

    def test_only_the_own_club(self):
        self.assertEqual(self.find("blitz", "sue"), ["blitz row"])
        with self.assertRaises(access.Denied):
            self.find("blitz", None)

    def test_an_empty_search_finds_nothing(self):
        self.assertEqual(self.find(""), [])

    def test_percent_and_underscore_are_ordinary(self):
        self.assertEqual(self.find("%"), ["blitz, 50% off"])
        self.assertEqual(self.find("b_itz"), [])

    def test_quotes_are_ordinary(self):
        self.assertEqual(self.find("Ann's"), ["Ann's lesson"])
        self.assertEqual(self.find("') > 0 OR ('1"), [])
