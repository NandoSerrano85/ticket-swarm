import unittest

from tests.helper import Case


class Serve(Case):
    def test_every_page_answers(self):
        for page in ("/", "/offer.html", "/about.html", "/app.css", "/seeds.js"):
            self.assertEqual(self.ask(page)[0], 200, page)
        self.assertIn("Seeds to swap", self.ask("/")[1])

    def test_what_is_not_there_is_not_found(self):
        for page in ("/nothing.html", "/../serve.py", "/%2e%2e/serve.py"):
            self.assertEqual(self.ask(page)[0], 404, page)

    def test_an_offer_joins_the_list(self):
        status, _ = self.ask("/api/offers", {"seed": "Leek", "packets": 2, "member": "Ada Okafor"})
        self.assertEqual(status, 201)
        self.assertEqual(self.ask("/data/seeds.json")[1][-1], {"seed": "Leek", "packets": 2, "member": "Ada Okafor"})

    def test_a_bad_offer_says_what_is_wrong_and_changes_nothing(self):
        before = self.ask("/data/seeds.json")[1]
        status, answer = self.ask("/api/offers", {"seed": " ", "packets": "many", "member": "x" * 81})
        self.assertEqual(status, 400)
        self.assertEqual(
            answer["errors"],
            {
                "seed": "Give the seed a name.",
                "packets": "Packets must be a whole number from 1 to 20.",
                "member": "Your name can have 80 letters at most.",
            },
        )
        self.assertEqual(self.ask("/data/seeds.json")[1], before)

    def test_a_reservation_takes_one_packet(self):
        self.assertEqual(
            self.ask("/api/reservations", {"seed": "Tomato", "name": "Wen Li"}), (201, {"seed": "Tomato", "packets": 0})
        )
        self.assertEqual(self.ask("/api/reservations", {"seed": "Tomato", "name": "Wen Li"})[0], 409)
        self.assertEqual(
            self.ask("/api/reservations", {"seed": "Tomato", "name": ""})[1]["errors"], {"name": "Tell us your name."}
        )
        self.assertEqual(self.ask("/api/reservations", {"seed": "Medlar", "name": "Wen Li"})[0], 404)


if __name__ == "__main__":
    unittest.main()
