from hall import outbox
from tests.helper import Case


class Flush(Case):
    def setUp(self):
        super().setUp()
        self.got, self.down = [], {"two"}
        for x in ("one", "two", "three"):
            outbox.put(self.con, 1, x)

    def send(self, member, text):
        if text in self.down:
            raise ConnectionError("no answer")
        self.got.append(text)

    def test_all_goes_well(self):
        self.down = set()
        self.assertEqual(outbox.flush(self.con, self.send), 3)
        self.assertEqual(outbox.flush(self.con, self.send), 0)
        self.assertEqual(self.got, ["one", "two", "three"])

    def test_the_others_are_still_sent(self):
        self.assertEqual(outbox.flush(self.con, self.send), 2)
        self.assertEqual(self.got, ["one", "three"])

    def test_what_failed_is_sent_later(self):
        outbox.flush(self.con, self.send)
        self.down = set()
        self.assertEqual(outbox.flush(self.con, self.send), 1)
        self.assertEqual(sorted(self.got), ["one", "three", "two"])

    def test_five_tries_and_no_more(self):
        tried = []

        def send(member, text):
            tried.append(text)
            raise ConnectionError("no answer")

        for _ in range(8):
            outbox.flush(self.con, send)
        self.assertEqual(tried.count("two"), 5)
        self.assertEqual(self.all("SELECT sent FROM messages"), [(0,)] * 3)
