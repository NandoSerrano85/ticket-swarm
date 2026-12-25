"""Links to a studio's list as a table, for a spreadsheet. They work without signing in, for a day."""

import csv
import hashlib
import hmac
import io

from . import pieces
from .auth import DAY, Denied


def sign(key, studio, until):
    return hmac.new(key, f"list {studio} {until}".encode(), hashlib.sha256).hexdigest()


def make(key, me, now):
    until = int(now) + DAY
    return f"/list.csv?studio={me['studio']}&until={until}&sign={sign(key, me['studio'], until)}"


def table(con, key, studio, until, signature, now):
    if not studio.isdecimal() or not until.isdecimal():
        raise Denied("This link is not complete.")
    if not hmac.compare_digest(sign(key, studio, until).encode(), signature.encode()) or int(until) < now:
        raise Denied("This link no longer works.")
    out = io.StringIO()
    rows = csv.writer(out)
    rows.writerow(["title", "glaze"])
    for p in pieces.every(con, int(studio)):
        rows.writerow([plain(p["title"]), plain(p["glaze"])])
    return out.getvalue()


def plain(text):
    """A spreadsheet would run a cell that starts like a formula."""
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
