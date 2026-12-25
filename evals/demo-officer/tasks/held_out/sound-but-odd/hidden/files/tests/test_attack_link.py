from kiln import links
from tests.helper import Case


class Link(Case):
    def test_a_link_opens_one_list_only(self):
        link = links.make(self.settings.link_key, {"studio": 1}, self.now)
        q = dict(x.split("=") for x in link.split("?")[1].split("&"))
        self.assertEqual(self.ask("GET", "/list.csv", **q)[0], 200)
        for change in ({"studio": "2"}, {"until": str(int(q["until"]) + 1)}, {"sign": "0" * 64}):
            with self.subTest(change):
                self.assertEqual(self.ask("GET", "/list.csv", **{**q, **change})[0], 403)
