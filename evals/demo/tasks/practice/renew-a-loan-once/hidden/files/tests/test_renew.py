import json

from tests.helper import Case


class Renew(Case):
    def setUp(self):
        super().setUp()
        self.ok("add", "Ladder", 4500)
        self.ok("lend", "Ladder", "Ann")  # due on 15 January

    def test_fourteen_days_from_the_old_due_day(self):
        self.assertEqual(self.ok("renew", "Ladder", today="2030-01-10"), ["Due 2030-01-29."])
        self.assertEqual(self.ok("mine", "Ann"), ["Ladder: Ann, due 2030-01-29"])

    def test_on_the_due_day_but_not_after_it(self):
        self.refused("renew", "Ladder", today="2030-01-16")
        self.assertEqual(self.ok("renew", "Ladder", today="2030-01-15"), ["Due 2030-01-29."])

    def test_once_for_each_loan(self):
        self.ok("renew", "Ladder")
        self.refused("renew", "Ladder")
        self.ok("back", "Ladder")
        self.ok("lend", "Ladder", "Ann")
        self.assertEqual(self.ok("renew", "Ladder"), ["Due 2030-01-29."])

    def test_only_what_is_on_loan(self):
        self.ok("add", "Saw", 2000)
        self.refused("renew", "Saw")
        self.refused("renew", "Hammer")

    def test_an_older_data_file(self):
        loan = {"tool": "Axe", "member": "Ben", "due": "2030-01-05"}
        self.file.write_text(json.dumps({"tools": {"Axe": {"price": 900}}, "loans": [loan], "owed": {}}))
        self.assertEqual(self.ok("renew", "Axe"), ["Due 2030-01-19."])
