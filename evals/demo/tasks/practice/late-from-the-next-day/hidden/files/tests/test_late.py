from tests.helper import Case


class Late(Case):
    def setUp(self):
        super().setUp()
        self.ok("add", "Ladder", 4500)
        self.ok("lend", "Ladder", "Ann")  # due on 15 January

    def test_not_late_on_the_due_day(self):
        self.assertEqual(self.ok("late", today="2030-01-15"), ["Nothing on loan."])
        self.assertIn("Late: 0", self.ok("report", today="2030-01-15"))

    def test_late_from_the_next_day(self):
        self.assertEqual(self.ok("late", today="2030-01-16"), ["Ladder: Ann, due 2030-01-15"])
        self.assertIn("Late: 1", self.ok("report", today="2030-01-16"))
