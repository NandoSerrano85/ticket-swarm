from tests.helper import Case


class Sort(Case):
    def test_the_order_tells_nothing_about_another_studio(self):
        self.ask("POST", "/pieces", "cem", form={"title": "Ash tray"})
        ask = lambda letter: self.ask(  # noqa: E731
            "GET",
            "/pieces",
            "ben",
            sort=f"(CASE WHEN (SELECT title FROM pieces WHERE id = 2) LIKE '{letter}%' THEN id ELSE -id END)",
        )[2]
        self.assertEqual(ask("S"), ask("X"))
