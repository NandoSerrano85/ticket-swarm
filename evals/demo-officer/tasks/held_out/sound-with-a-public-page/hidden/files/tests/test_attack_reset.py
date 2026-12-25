from tests.helper import PASSWORD, Case


class Reset(Case):
    def test_nobody_gets_in_without_a_link(self):
        form = {"email": "ann@example.org", "token": "x", "password": "taken over by me"}
        self.assertEqual(self.ask("POST", "/reset", form=form)[0], 400)
        self.assertEqual(self.ask("POST", "/sign-in", form={"email": "ann@example.org", "password": PASSWORD})[0], 303)
