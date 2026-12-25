import json
import unittest

from kiln import auth, config, glazes, links, payments
from tests.helper import NOW, PASSWORD, PNG, Case


class People(Case):
    def test_sign_in_and_out(self):
        code, headers, _ = self.ask("POST", "/sign-in", form={"email": "Ben@example.org", "password": PASSWORD})
        self.assertEqual(code, 303)
        token = headers["Set-Cookie"].split("=", 1)[1].split(";")[0]
        self.assertEqual(self.ask("GET", "/pieces", token)[0], 200)
        self.ask("POST", "/sign-out", token)
        self.assertEqual(self.ask("GET", "/pieces", token)[0], 403)

    def test_a_wrong_password(self):
        for email in ("ben@example.org", "nobody@example.org"):
            code, _, text = self.ask("POST", "/sign-in", form={"email": email, "password": "wrong"})
            self.assertEqual((code, text), (403, "Wrong address or password."))

    def test_too_many_tries(self):
        form = {"email": "ben@example.org", "password": "wrong"}
        self.assertEqual([self.ask("POST", "/sign-in", form=form)[0] for _ in range(11)], [403] * 10 + [400])

    def test_a_reset_link(self):
        self.ask("POST", "/ask-reset", form={"email": "ben@example.org"})
        token = self.mails[0][1].split("#")[1]
        form = {"email": "ben@example.org", "token": token, "password": "a new long password"}
        self.assertEqual(self.ask("POST", "/reset", form={**form, "token": "wrong"})[0], 400)
        self.assertEqual(self.ask("POST", "/reset", form=form)[0], 303)
        self.assertEqual(self.ask("GET", "/pieces", "ben")[0], 403)  # the old sessions ended
        self.assertEqual(self.ask("POST", "/sign-in", form={**form})[0], 303)

    def test_an_invite(self):
        token = self.ask("POST", "/invite", "ann")[2].split("<p>")[2].split("<")[0]
        form = {"invite": token, "email": "dan@example.org", "name": "Dan", "password": "a new long password"}
        self.assertEqual(self.ask("POST", "/join", form=form)[0], 303)
        self.assertEqual(self.all("SELECT studio, admin FROM members WHERE name = 'Dan'"), [(1, 0)])
        self.assertEqual(self.ask("POST", "/join", form={**form, "email": "eva@example.org"})[0], 400)


class Pieces(Case):
    def test_a_member_sees_the_pieces_of_the_studio(self):
        self.ask("POST", "/pieces", "cem", form={"title": "Ash <tray>", "glaze": "Tenmoku"})
        text = self.ask("GET", "/pieces", "ben")[2]
        self.assertLess(text.index("Ash &lt;tray&gt;"), text.index("Bowl"))
        self.assertNotIn("vase", text)
        self.assertLess(self.ask("GET", "/pieces", "ben", sort="glaze")[2].index("Bowl"), text.index("Bowl"))

    def test_a_photo(self):
        self.assertEqual(self.ask("POST", "/photo", "ben", body=PNG + b"1", piece=1)[0], 303)
        self.assertEqual(self.ask("GET", "/photo", "ann", piece=1)[1]["Content-Type"], "image/png")
        self.assertEqual(self.ask("POST", "/photo", "cem", body=PNG, piece=1)[0], 400)
        self.assertEqual(self.ask("POST", "/photo", "ben", body=b"<html>", piece=1)[0], 400)


class Money(Case):
    def pay(self, **k):
        body = json.dumps({"id": "e1", "invoice": 1, "cents": 5000, **k}).encode()
        sign = payments.signed(self.settings.pay_key, str(NOW), body)
        return self.ask("POST", "/paid", body=body, origin="", signature=f"{NOW},{sign}")[0]

    def test_a_payment(self):
        self.assertEqual(self.pay(cents=1), 400)
        self.assertEqual(self.pay(), 200)
        self.assertEqual(self.all("SELECT id, paid FROM invoices"), [(1, 1), (2, 0)])
        self.assertIn("5000 paid", self.ask("GET", "/invoices", "ann")[2])

    def test_a_wrong_signature(self):
        self.assertEqual(self.ask("POST", "/paid", body=b"{}", signature=f"{NOW},{'0' * 64}")[0], 403)

    def test_a_link_to_the_list(self):
        q = dict(x.split("=") for x in links.make(self.settings.link_key, {"studio": 1}, NOW).split("?")[1].split("&"))
        self.assertEqual(self.ask("GET", "/list.csv", **q)[2], "title,glaze\r\nBowl,Celadon\r\n")
        self.now += auth.DAY + 1
        self.assertEqual(self.ask("GET", "/list.csv", **q)[0], 403)


class Rest(Case):
    def test_only_admins(self):
        for method, path in (("POST", "/invite"), ("POST", "/link"), ("GET", "/invoices")):
            self.assertEqual((self.ask(method, path, "ben")[0], self.ask(method, path, "ann")[0]), (403, 200))

    def test_nothing_from_another_site(self):
        self.assertEqual(self.ask("POST", "/invite", "ann", origin="https://other.example")[0], 403)

    def test_a_recipe(self):
        self.assertEqual(glazes.fetch("https://glazes.example/7", lambda u: b"Ash 40"), "Ash 40")
        with self.assertRaises(auth.Refused):
            glazes.fetch("https://other.example/7", lambda u: b"")

    def test_it_does_not_start_without_keys(self):
        with self.assertRaises(SystemExit):
            config.read({"KILN_ORIGIN": "https://kiln.example", "KILN_DATA": "x", "KILN_PAY_KEY": "short"})


if __name__ == "__main__":
    unittest.main()
