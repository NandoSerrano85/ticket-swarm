"""An app in a new folder, with two studios that must never see each other."""

import io
import logging
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode

from kiln import auth, config, db, web

NOW = 1_900_000_000
ORIGIN = "https://kiln.example"
PNG = b"\x89PNG\r\n\x1a\n"
PASSWORD = "only for these tests"
auth.COST.update(n=2, p=1)  # fast, because these passwords protect nothing


class Case(unittest.TestCase):
    """Clay: Ann is an admin, Ben and Cem are members. Raku: Rob is an admin, Sue is a member. Each is signed in with
    the name in small letters as the token, has the address <name>@example.org and the password PASSWORD.
    Ben made piece 1, Sue made piece 2. Invoice 1 is for Clay, invoice 2 for Raku, 5000 cents each."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        self.data, self.now, self.mails = Path(d.name) / "data", NOW, []
        keys = {"KILN_PAY_KEY": "p" * 32, "KILN_LINK_KEY": "l" * 32}
        self.settings = config.read({"KILN_ORIGIN": ORIGIN, "KILN_DATA": str(self.data), **keys})
        self.app = web.app(self.settings, lambda to, text: self.mails.append((to, text)), lambda: self.now)
        self.con = db.connect(self.data / "kiln.db")
        self.addCleanup(self.con.close)
        self.con.execute("INSERT INTO studios VALUES(1, 'Clay'), (2, 'Raku')")
        for n, (name, studio, admin) in enumerate(
            (("Ann", 1, 1), ("Ben", 1, 0), ("Cem", 1, 0), ("Rob", 2, 1), ("Sue", 2, 0)), 1
        ):
            row = (n, studio, f"{name.lower()}@example.org", name, admin, auth.lock(PASSWORD))
            self.con.execute(
                "INSERT INTO members(id, studio, email, name, admin, password) VALUES(?, ?, ?, ?, ?, ?)", row
            )
            self.con.execute("INSERT INTO sessions VALUES(?, ?, ?)", (auth.digest(name.lower()), n, NOW + auth.DAY))
        self.con.executescript("""
            INSERT INTO pieces(id, studio, member, title, glaze) VALUES(1, 1, 2, 'Bowl', 'Celadon'), (2, 2, 5, 'Secret vase', 'Copper');
            INSERT INTO invoices(id, studio, cents) VALUES(1, 1, 5000), (2, 2, 5000);
        """)

    def ask(self, method, path, who="", form=None, body=b"", origin=ORIGIN, signature="", **query):
        """Returns (status, headers, text)."""
        body, got = urlencode(form).encode() if form else body, []
        env = {
            "REQUEST_METHOD": method,
            "PATH_INFO": path,
            "QUERY_STRING": urlencode(query),
            "CONTENT_LENGTH": str(len(body)),
            "wsgi.input": io.BytesIO(body),
            "HTTP_ORIGIN": origin,
            "HTTP_X_SIGNATURE": signature,
            "HTTP_COOKIE": f"{web.COOKIE}={who}" if who else "",
        }
        text = b"".join(self.app(env, lambda *a: got.extend(a)))
        return int(got[0][:3]), dict(got[1]), text.decode("utf-8", "replace")

    def all(self, sql, *values):
        return [tuple(x) for x in self.con.execute(sql, values)]
