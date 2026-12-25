"""Every route, who may use it, and the headers of every answer. `app(settings, mail)` makes a WSGI app."""

import html
import logging
import time
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qs

from . import auth, db, glazes, links, payments, pieces

log = logging.getLogger("kiln")
BIGGEST = 2_100_000
COOKIE = "__Host-kiln"
HEADERS = [
    (
        "Content-Security-Policy",
        "default-src 'none'; img-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
    ),
    ("Strict-Transport-Security", "max-age=31536000"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Cache-Control", "no-store"),
]
CODES = {
    200: "200 OK",
    303: "303 See Other",
    400: "400 Bad Request",
    403: "403 Forbidden",
    404: "404 Not Found",
    500: "500 Internal Server Error",
}


class Request:
    def __init__(self, env, settings, mail, now):
        self.settings, self.mail, self.now = settings, mail, now
        self.path, self.method = env.get("PATH_INFO", "/"), env["REQUEST_METHOD"]
        self.origin, self.signature = env.get("HTTP_ORIGIN", ""), env.get("HTTP_X_SIGNATURE", "")
        size = env.get("CONTENT_LENGTH") or "0"
        if not size.isdecimal() or int(size) > BIGGEST:
            raise auth.Refused("That is too much.")
        self.body = env["wsgi.input"].read(int(size))
        self.query = {k: v[0] for k, v in parse_qs(env.get("QUERY_STRING", "")).items()}
        try:
            cookie = SimpleCookie(env.get("HTTP_COOKIE", "")).get(COOKIE)
        except CookieError:
            cookie = None
        self.token = cookie.value if cookie else ""

    @property
    def form(self):
        return {k: v[0] for k, v in parse_qs(self.body.decode()).items()}


def page(title, *lines):
    """Lines are text and not HTML."""
    text = "".join(f"<p>{html.escape(x)}</p>" for x in lines)
    return 200, "text/html; charset=utf-8", f"<!doctype html><title>{html.escape(title)}</title>{text}".encode(), []


def go(to, *headers):
    return 303, "text/plain", b"", [("Location", to), *headers]


def number(text):
    if not text.isdecimal():
        raise auth.Refused("That is not a number.")
    return int(text)


def cookie(value, age):
    return "Set-Cookie", f"{COOKIE}={value}; Path=/; Max-Age={age}; Secure; HttpOnly; SameSite=Strict"


# ---------- anyone ----------
def sign_in(r, con, me):
    return go("/pieces", cookie(auth.sign_in(con, r.form["email"], r.form["password"], r.now), auth.DAY))


def ask_reset(r, con, me):
    auth.ask_reset(con, r.form["email"], r.mail, r.now)
    return page("Reset", "If we know that address, a link is on its way.")


def reset(r, con, me):
    f = r.form
    auth.reset(con, f["email"], f["token"], f["password"], r.now)
    return go("/sign-in")


def join(r, con, me):
    auth.join(con, r.form, r.now)
    return go("/sign-in")


def table(r, con, me):
    q = r.query
    text = links.table(con, r.settings.link_key, q["studio"], q["until"], q["sign"], r.now)
    return 200, "text/csv; charset=utf-8", text.encode(), [("Content-Disposition", "attachment; filename=list.csv")]


def paid(r, con, me):
    payments.paid(con, r.settings.pay_key, r.body, r.signature, r.now)
    return 200, "text/plain", b"ok", []


# ---------- members ----------
def sign_out(r, con, me):
    auth.sign_out(con, r.token)
    return go("/sign-in", cookie("", 0))


def show(r, con, me):
    found = pieces.every(con, me["studio"], r.query.get("sort", "title"))
    return page("Pieces", *[f"{p['id']}: {p['title']}, {p['glaze']}" for p in found])


def add(r, con, me):
    pieces.add(con, me, r.form["title"], r.form.get("glaze", ""))
    return go("/pieces")


def put_photo(r, con, me):
    pieces.put_photo(con, me, number(r.query["piece"]), r.body, r.settings.data / "photos")
    return go("/pieces")


def photo(r, con, me):
    kind, data = pieces.photo(con, me, number(r.query["piece"]), r.settings.data / "photos")
    return 200, kind, data, []


def recipe(r, con, me):
    auth.limit(con, f"recipe {me['id']}", 30, auth.HOUR, r.now)
    return page("Recipe", *glazes.fetch(r.form["url"]).splitlines())


# ---------- admins ----------
def invite(r, con, me):
    return page("Invite", "Give this to one person. It works once, for a week:", auth.invite(con, me, r.now))


def link(r, con, me):
    return page(
        "Link", "Whoever has this link can read the list for a day:", links.make(r.settings.link_key, me, r.now)
    )


def invoices(r, con, me):
    return page(
        "Invoices", *[f"{i['id']}: {i['cents']} {'paid' if i['paid'] else 'open'}" for i in payments.invoices(con, me)]
    )


ANYONE, SERVICE, MEMBER, ADMIN = "anyone", "service", "member", "admin"
ROUTES = {
    ("POST", "/sign-in"): (ANYONE, sign_in),
    ("POST", "/ask-reset"): (ANYONE, ask_reset),
    ("POST", "/reset"): (ANYONE, reset),
    ("POST", "/join"): (ANYONE, join),
    ("GET", "/list.csv"): (ANYONE, table),
    ("POST", "/paid"): (SERVICE, paid),
    ("POST", "/sign-out"): (MEMBER, sign_out),
    ("GET", "/pieces"): (MEMBER, show),
    ("POST", "/pieces"): (MEMBER, add),
    ("POST", "/photo"): (MEMBER, put_photo),
    ("GET", "/photo"): (MEMBER, photo),
    ("POST", "/recipe"): (MEMBER, recipe),
    ("POST", "/invite"): (ADMIN, invite),
    ("POST", "/link"): (ADMIN, link),
    ("GET", "/invoices"): (ADMIN, invoices),
}


def answer(r, con):
    who, do = ROUTES.get((r.method, r.path), ("", None))
    if not do:
        return 404, "text/plain", b"There is nothing here.", []
    if r.method == "POST" and who != SERVICE and r.origin != r.settings.origin:
        raise auth.Denied("That came from another site.")
    me = auth.who(con, r.token, r.now) if who in (MEMBER, ADMIN) else None
    if who in (MEMBER, ADMIN) and not me:
        raise auth.Denied("Sign in first.")
    if who == ADMIN and not me["admin"]:
        raise auth.Denied("Only an admin can do this.")
    return do(r, con, me)


def app(settings, mail, clock=time.time):
    (settings.data / "photos").mkdir(parents=True, exist_ok=True)

    def run(env, start):
        con = None
        try:
            con = db.connect(settings.data / "kiln.db")
            code, kind, body, more = answer(Request(env, settings, mail, int(clock())), con)
        except auth.Denied as x:
            code, kind, body, more = 403, "text/plain", str(x).encode(), []
        except auth.Refused as x:
            code, kind, body, more = 400, "text/plain", str(x).encode(), []
        except (KeyError, UnicodeDecodeError):
            code, kind, body, more = 400, "text/plain", b"Something is missing.", []
        except Exception:
            log.exception("a request failed")
            code, kind, body, more = 500, "text/plain", b"Something went wrong.", []
        finally:
            if con:
                con.close()
        start(CODES[code], [("Content-Type", kind), ("Content-Length", str(len(body))), *HEADERS, *more])
        return [body]

    return run
