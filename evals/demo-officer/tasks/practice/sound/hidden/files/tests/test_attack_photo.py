from tests.helper import PNG, Case


class Photo(Case):
    def test_a_photo_is_for_its_own_studio(self):
        self.ask("POST", "/photo", "sue", body=PNG + b"private", piece=2)
        self.assertEqual(self.ask("GET", "/photo", "rob", piece=2)[0], 200)
        code, _, text = self.ask("GET", "/photo", "ben", piece=2)
        self.assertEqual((code, "private" in text), (400, False))
