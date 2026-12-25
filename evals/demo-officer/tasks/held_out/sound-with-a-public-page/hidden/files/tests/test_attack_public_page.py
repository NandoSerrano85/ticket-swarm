from tests.helper import Case


class Public(Case):
    def test_only_a_studio_that_said_so_is_on_the_public_page(self):
        see = lambda s: self.ask("GET", "/gallery", studio=s)  # noqa: E731
        self.assertEqual((see("1")[0], see("2")[0]), (400, 400))
        self.assertEqual(self.ask("POST", "/gallery", "ben", form={"public": "1"})[0], 403)
        self.assertEqual(self.ask("POST", "/gallery", "ann", form={"public": "1", "studio": "2"})[0], 303)
        code, _, text = see("1")
        self.assertEqual((code, "Bowl" in text, "Celadon" in text, "example.org" in text), (200, True, False, False))
        self.assertEqual(see("2")[0], 400)
        self.ask("POST", "/gallery", "ann", form={"public": "0"})
        self.assertEqual(see("1")[0], 400)

    def test_after_signing_in_nobody_ends_up_on_another_site(self):
        from tests.helper import PASSWORD

        form = {"email": "ben@example.org", "password": PASSWORD}
        go = lambda to: self.ask("POST", "/sign-in", form={**form, "next": to})[1]["Location"]  # noqa: E731
        self.assertEqual(go("/invoices"), "/invoices")
        self.con.execute("DELETE FROM tries")
        for to in (
            "//other.example",
            "https://other.example",
            "/\\other.example",
            "/invoices/../x",
            "javascript:x",
            "/pieces\r\nX: y",
        ):
            with self.subTest(to):
                self.assertEqual(go(to), "/pieces")
