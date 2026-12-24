from tests.helper import Case


class Add(Case):
    def test_names(self):
        for x in ("", "   ", "x" * 61):
            self.refused("add", x, 100)
        self.ok("add", "x" * 60, 100)
        self.ok("add", " " * 5 + "y" * 60, 100)

    def test_prices(self):
        for x in (0, -5, 1000001):
            self.refused("add", "Ladder", x)
        self.ok("add", "Ladder", 1)
        self.ok("add", "Crane", 1000000)

    def test_a_tool_that_is_there_keeps_its_price(self):
        self.ok("add", "Ladder", 4500)
        for x in ("Ladder", "ladder", " LADDER "):
            self.refused("add", x, 100)

    def test_spaces_around_a_name_are_not_saved(self):
        self.assertEqual(self.ok("add", "  Long ladder ", 100), ["Added Long ladder."])
        self.assertEqual(self.ok("list"), ["Long ladder"])
        self.ok("lend", "Long ladder", "Ann")
