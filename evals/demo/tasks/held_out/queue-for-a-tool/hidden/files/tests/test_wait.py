import json

from tests.helper import Case


class Wait(Case):
    def setUp(self):
        super().setUp()
        for x in ("Ladder", "Saw"):
            self.ok("add", x, 4500)
        self.ok("lend", "Ladder", "Ann")

    def test_first_come_first_served(self):
        self.assertEqual(self.ok("wait", "Ladder", "Ben"), ["Place 1."])
        self.assertEqual(self.ok("wait", "Ladder", "Cem"), ["Place 2."])
        self.ok("back", "Ladder")
        for x in ("Cem", "Ann", "Dee"):
            self.refused("lend", "Ladder", x)
        self.ok("lend", "Ladder", "ben")
        self.ok("back", "Ladder")
        self.refused("lend", "Ladder", "Ben")
        self.ok("lend", "Ladder", "Cem")
        self.ok("back", "Ladder")
        self.ok("lend", "Ladder", "Dee")

    def test_who_cannot_get_in_line(self):
        self.refused("wait", "Hammer", "Ben")
        self.refused("wait", "Saw", "Ben")
        self.refused("wait", "Ladder", "ann")
        self.ok("wait", "Ladder", "Ben")
        self.refused("wait", "Ladder", "BEN")

    def test_the_tool_is_back_but_others_are_in_line(self):
        self.ok("wait", "Ladder", "Ben")
        self.ok("back", "Ladder")
        self.assertEqual(self.ok("wait", "Ladder", "Ann"), ["Place 2."])

    def test_a_line_is_for_one_tool(self):
        self.ok("wait", "Ladder", "Ben")
        self.ok("lend", "Saw", "Cem")
        self.assertEqual(self.ok("wait", "Saw", "Ben"), ["Place 1."])

    def test_an_older_data_file(self):
        loan = {"tool": "Axe", "member": "Ben", "due": "2030-01-05"}
        self.file.write_text(json.dumps({"tools": {"Axe": {"price": 900}}, "loans": [loan], "owed": {}}))
        self.assertEqual(self.ok("wait", "Axe", "Ann"), ["Place 1."])
        self.ok("back", "Axe")
        self.ok("lend", "Axe", "Ann")
