from tests.helper import Case


class Mine(Case):
    def setUp(self):
        super().setUp()
        for tool, member in (("Axe", "Ann"), ("Drill", "Anna"), ("Rake", "Joann"), ("Saw", "ANN")):
            self.ok("add", tool, 1000)
            self.ok("lend", tool, member)

    def test_only_that_member(self):
        self.assertEqual(self.ok("mine", "Anna"), ["Drill: Anna, due 2030-01-15"])
        self.assertEqual(self.ok("mine", "ann"), ["Axe: Ann, due 2030-01-15", "Saw: ANN, due 2030-01-15"])

    def test_a_part_of_a_name_shows_nothing(self):
        for x in ("An", "A", "", "nn"):
            self.assertEqual(self.ok("mine", x), ["Nothing on loan."])
