from tests.helper import Case


class Shed(Case):
    def test_a_loan_from_start_to_end(self):
        self.ok("add", "Ladder", 4500)
        self.assertEqual(self.ok("lend", "Ladder", "Ann"), ["Due 2030-01-15."])
        self.assertEqual(self.ok("mine", "ann"), ["Ladder: Ann, due 2030-01-15"])
        self.assertEqual(self.ok("back", "Ladder"), ["Thank you."])
        self.assertEqual(self.ok("mine", "Ann"), ["Nothing on loan."])

    def test_a_tool_can_be_out_only_once(self):
        self.ok("add", "Ladder", 4500)
        self.ok("lend", "Ladder", "Ann")
        self.refused("lend", "Ladder", "Ben")

    def test_what_is_not_there_is_refused(self):
        self.refused("lend", "Ladder", "Ann")
        self.refused("back", "Ladder")
        self.ok("add", "Ladder", 4500)
        self.refused("back", "Ladder")

    def test_the_list_is_in_order_and_capitals_make_no_difference(self):
        for x in ("saw", "Drill", "axe", "Rake"):
            self.ok("add", x, 1000)
        self.ok("lend", "Rake", "Ann")
        self.assertEqual(self.ok("list"), ["axe", "Drill", "Rake (out)", "saw"])

    def test_a_late_tool_costs_50_cents_a_day(self):
        self.ok("add", "Ladder", 4500)
        self.ok("lend", "Ladder", "Ann")
        self.assertEqual(self.ok("late", today="2030-01-10"), ["Nothing on loan."])
        self.assertEqual(self.ok("late", today="2030-01-18"), ["Ladder: Ann, due 2030-01-15"])
        self.assertEqual(self.ok("back", "Ladder", today="2030-01-18"), ["Late fee: $1.50"])
        self.assertEqual(self.ok("report"), ["Tools: 1", "On loan: 0", "Late: 0", "Owed: $1.50"])
