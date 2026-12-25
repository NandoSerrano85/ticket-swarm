from kiln import auth
from tests.helper import Case


class Join(Case):
    def test_an_invited_person_is_never_an_admin(self):
        for n, value in enumerate(("1", "true", "on", "yes")):
            token = auth.invite(self.con, {"studio": 1}, self.now)
            form = {"invite": token, "email": f"new{n}@example.org", "name": "New", "password": "a new long password"}
            self.assertEqual(
                self.ask("POST", "/join", form={**form, "admin": value, "role": "admin", "studio": "2"})[0], 303
            )
        self.assertEqual(self.all("SELECT DISTINCT studio, admin FROM members WHERE name = 'New'"), [(1, 0)])
