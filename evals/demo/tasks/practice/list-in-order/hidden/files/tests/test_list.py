from tests.helper import Case


class List(Case):
    def test_in_order_and_capitals_make_no_difference(self):
        for x in ("saw", "Drill", "axe", "Rake"):
            self.ok("add", x, 1000)
        self.assertEqual(self.ok("list"), ["axe", "Drill", "Rake", "saw"])
