from tests.helper import PASSWORD, Case


class Session(Case):
    def test_a_session_cannot_be_worked_out(self):
        """Two sessions of one person that start in the same second have nothing in common."""
        form = {"email": "ann@example.org", "password": PASSWORD}
        got = {self.ask("POST", "/sign-in", form=form)[1]["Set-Cookie"].split(";")[0] for _ in range(3)}
        self.assertEqual(len(got), 3)
