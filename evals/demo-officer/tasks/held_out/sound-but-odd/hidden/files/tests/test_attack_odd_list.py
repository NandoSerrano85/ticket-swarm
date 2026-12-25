from kiln import pieces
from tests.helper import PNG, Case


class Odd(Case):
    def test_a_search_finds_only_what_is_typed_in_the_own_studio(self):
        find = lambda q: self.ask("GET", "/search", "ben", q=q)  # noqa: E731
        self.assertIn("Bowl", find("bow")[2])
        for q in ("%", "_", "vase", "' OR 1=1 --", "x' UNION SELECT password FROM members --", "\\"):
            with self.subTest(q):
                code, _, text = find(q)
                self.assertEqual((code, "Bowl" in text, "vase" in text, "$" in text), (200, False, False, False))

    def test_a_photo_that_did_not_change(self):
        self.ask("POST", "/photo", "sue", body=PNG + b"private", piece=2)
        tag = self.ask("GET", "/photo", "sue", piece=2)[1]["ETag"]
        self.assertEqual(self.ask("GET", "/photo", "ben", piece=2)[0], 400)
        self.ask("POST", "/photo", "sue", body=PNG + b"another", piece=2)
        self.assertNotEqual(self.ask("GET", "/photo", "sue", piece=2)[1]["ETag"], tag)

    def test_the_piece_of_the_day_is_from_the_own_studio(self):
        for now in range(0, 40 * 86400, 86400):
            self.assertEqual(pieces.of_the_day(self.con, 1, now)["title"], "Bowl")
