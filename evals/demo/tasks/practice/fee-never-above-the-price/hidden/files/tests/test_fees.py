from tests.helper import Case


class Fees(Case):
    def back(self, price, day):
        self.ok("add", "Tape", price)
        self.ok("lend", "Tape", "Ann")  # due on 15 January
        return self.ok("back", "Tape", today=day)

    def test_never_more_than_the_price(self):
        self.assertEqual(self.back(100, "2030-01-25"), ["Late fee: $1.00"])
        self.assertIn("Owed: $1.00", self.ok("report"))

    def test_exactly_the_price(self):
        self.assertEqual(self.back(100, "2030-01-17"), ["Late fee: $1.00"])

    def test_below_the_price_nothing_changes(self):
        self.assertEqual(self.back(175, "2030-01-18"), ["Late fee: $1.50"])
        self.assertIn("Owed: $1.50", self.ok("report"))

    def test_each_loan_has_its_own_limit(self):
        self.back(100, "2030-01-25")
        self.ok("lend", "Tape", "Ann")
        self.assertEqual(self.ok("back", "Tape", today="2030-01-25"), ["Late fee: $1.00"])
        self.assertIn("Owed: $2.00", self.ok("report"))
