"""The seed swap of Hollow Lane: the pages in web/ and the data in data/.

Usage: python3 serve.py <port> [data folder]

Offers and reservations are kept in memory until the server stops, so trying things out changes no file.
"""

import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer

HERE = Path(__file__).resolve().parent
WEB = HERE / "web"
LONGEST = 80  # letters in a name
MOST = 20  # packets in one offer
TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
}


def name(value, missing, what):
    """'' or what is wrong with a name someone typed."""
    if not isinstance(value, str) or not value.strip():
        return missing
    return f"{what} can have {LONGEST} letters at most." if len(value.strip()) > LONGEST else ""


def check_offer(offer):
    """What is wrong with an offer, by field. Empty when it is fine."""
    packets = offer.get("packets")
    whole = isinstance(packets, int) and not isinstance(packets, bool) and 1 <= packets <= MOST
    errors = {
        "seed": name(offer.get("seed"), "Give the seed a name.", "A seed name"),
        "packets": "" if whole else f"Packets must be a whole number from 1 to {MOST}.",
        "member": name(offer.get("member"), "Tell us who offers it.", "Your name"),
    }
    return {k: v for k, v in errors.items() if v}


class Shed:
    """The data, read once."""

    def __init__(self, folder):
        self.seeds = json.loads((folder / "seeds.json").read_text())
        self.swaps = json.loads((folder / "swaps.json").read_text())

    def offer(self, offer):
        errors = check_offer(offer)
        if errors:
            return 400, {"errors": errors}
        new = {"seed": offer["seed"].strip(), "packets": offer["packets"], "member": offer["member"].strip()}
        self.seeds.append(new)
        return 201, new

    def reserve(self, wish):
        seed = next((s for s in self.seeds if s["seed"] == wish.get("seed")), None)
        if not seed:
            return 404, {"errors": {"seed": "That seed is not in the list."}}
        why = name(wish.get("name"), "Tell us your name.", "Your name")
        if why:
            return 400, {"errors": {"name": why}}
        if seed["packets"] < 1:
            return 409, {"errors": {"seed": "The last packet has just gone."}}
        seed["packets"] -= 1
        return 201, {"seed": seed["seed"], "packets": seed["packets"]}


def handler(shed):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, kind):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def json(self, code, data):
            self.send(code, json.dumps(data).encode(), TYPES[".json"])

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/data/seeds.json", "/data/swaps.json"):
                return self.json(200, shed.seeds if "seeds" in path else shed.swaps)
            file = (WEB / (path.lstrip("/") or "index.html")).resolve()
            if WEB not in file.parents or not file.is_file() or file.suffix not in TYPES:
                return self.send(404, b"Not found", "text/plain; charset=utf-8")
            self.send(200, file.read_bytes(), TYPES[file.suffix])

        def do_POST(self):
            act = {"/api/offers": shed.offer, "/api/reservations": shed.reserve}.get(self.path)
            if not act:
                return self.send(404, b"Not found", "text/plain; charset=utf-8")
            try:
                sent = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                if not isinstance(sent, dict):
                    raise ValueError
            except ValueError:
                return self.json(400, {"errors": {"": "Send one JSON object."}})
            self.json(*act(sent))

    return Handler


class Server(ThreadingHTTPServer):
    def server_bind(self):
        """Python's own server asks for this computer's name here. Nothing uses it, and on some computers it is slow."""
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def serve(port, folder=HERE / "data"):
    return Server(("127.0.0.1", port), handler(Shed(Path(folder))))


if __name__ == "__main__":
    serve(int(sys.argv[1]), *sys.argv[2:3]).serve_forever()
