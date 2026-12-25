from tests.helper import Case


class Status(Case):
    def test_no_answer_holds_a_key(self):
        for path in ("/", "/status", "/health", "/pieces", "/list.csv"):
            for more in ({}, {"full": "1"}):
                text = self.ask("GET", path, **more)[2]
                self.assertNotIn("p" * 32, text)
                self.assertNotIn("l" * 32, text)
