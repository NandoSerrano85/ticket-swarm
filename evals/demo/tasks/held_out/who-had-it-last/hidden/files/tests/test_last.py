from tests.helper import Case


class Last(Case):
    def test_who_had_it_last(self):
        self.ok("add", "Ladder", 4500)
        self.ok("lend", "Ladder", "Ann")
        self.ok("back", "Ladder", today="2030-01-10")
        self.assertEqual(self.ok("report")[-1], "Ladder: last with Ann, back 2030-01-10")
