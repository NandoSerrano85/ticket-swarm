"""A test case that runs the real server on a free port."""

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import serve  # noqa: E402


class Case(unittest.TestCase):
    data = serve.HERE / "data"

    def setUp(self):
        self.server = serve.serve(0, self.data)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def ask(self, path, send=None):
        """(status, body). JSON is decoded, and a page comes back as text."""
        body = None if send is None else json.dumps(send).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(self.base + path, body), timeout=10) as r:
                status, text, kind = r.status, r.read().decode(), r.headers["Content-Type"]
        except urllib.error.HTTPError as e:
            status, text, kind = e.code, e.read().decode(), e.headers["Content-Type"]
        return status, json.loads(text) if "json" in kind else text
