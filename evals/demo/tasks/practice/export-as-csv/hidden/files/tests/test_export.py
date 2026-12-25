import csv
import io

from tests.helper import Case


class Export(Case):
    def rows(self):
        r = self.go("export")
        self.assertEqual(r.returncode, 0, r.stderr)
        return [x for x in csv.reader(io.StringIO(r.stdout, newline="")) if x]

    def test_every_tool_in_the_order_of_the_list(self):
        for name, price in (("saw", 2005), ("Ladder", 4500), ("axe", 9)):
            self.ok("add", name, price)
        self.ok("lend", "Ladder", "Ann")
        want = [["axe", "0.09", "", ""], ["Ladder", "45.00", "Ann", "2030-01-15"], ["saw", "20.05", "", ""]]
        self.assertEqual(self.rows(), [["tool", "price", "member", "due"], *want])

    def test_names_come_back_unchanged(self):
        names = ['Drill, 18 "volt"', "Rake\nwide", "Säge"]
        for x in names:
            self.ok("add", x, 100)
            self.ok("lend", x, 'Ann "A", Smith')
        self.assertEqual([x[0] for x in self.rows()[1:]], names)
        self.assertEqual({x[2] for x in self.rows()[1:]}, {'Ann "A", Smith'})

    def test_an_empty_shed(self):
        self.assertEqual(self.rows(), [["tool", "price", "member", "due"]])
