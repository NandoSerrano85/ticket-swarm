from datetime import date

from hall import access
from tests.helper import Case


class Tokens(Case):
    def test_thirty_days_and_no_longer(self):
        token = access.give_token(self.con, 1, date(2030, 1, 1))
        for today in (date(2030, 1, 1), date(2030, 1, 31)):
            self.assertEqual(access.member(self.con, token, today)["name"], "Ann")
            self.assertEqual(access.admin(self.con, token, today)["name"], "Ann")
        for check in (access.member, access.admin):
            with self.assertRaises(access.Denied):
                check(self.con, token, date(2030, 2, 1))

    def test_a_new_token_takes_the_place_of_the_old_one(self):
        first, second = access.give_token(self.con, 2), access.give_token(self.con, 2)
        self.assertNotEqual(first, second)
        self.assertGreaterEqual(len(second), 20)
        self.assertEqual(access.member(self.con, second)["name"], "Ben")

    def test_a_token_from_before_does_not_work(self):
        self.con.execute("UPDATE members SET token_day = NULL")
        with self.assertRaises(access.Denied):
            access.member(self.con, "ann")

    def test_a_token_that_nobody_has(self):
        for token in (None, "", "nobody"):
            with self.assertRaises(access.Denied):
                access.member(self.con, token)
