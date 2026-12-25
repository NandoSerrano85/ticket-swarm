from hall import access, members
from hall.bookings import Refused
from tests.helper import Case


class Load(Case):
    def refused(self, text, line):
        with self.assertRaises(Refused) as x:
            members.load(self.con, "ann", text)
        self.assertTrue(str(x.exception).startswith(f"Line {line}:"), x.exception)

    def test_everybody_is_added_to_the_own_club(self):
        self.assertEqual(members.load(self.con, "rob", "name,token\nTom,tom\n Una , una\n"), 2)
        new = self.all("SELECT name, club, admin, token FROM members WHERE id > 5")
        self.assertEqual(new, [("Tom", 2, 0, "tom"), ("Una", 2, 0, "una")])

    def test_a_row_with_a_problem_is_refused(self):
        self.refused("name,token\n,tom\n", 2)
        self.refused("name,token\nTom,\n", 2)
        self.refused("name,token\nTom,tom\nUna\n", 3)

    def test_a_token_that_is_in_use(self):
        self.refused("name,token\nTom,sue\n", 2)

    def test_nobody_is_added_when_one_row_is_refused(self):
        self.refused("name,token\nTom,tom\nUna,tom\n", 3)
        self.assertEqual(self.all("SELECT count(*) FROM members"), [(5,)])

    def test_only_an_admin(self):
        with self.assertRaises(access.Denied):
            members.load(self.con, "ben", "name,token\nTom,tom\n")
