"""Invoices, and what the payment service tells us about them."""

import hashlib
import hmac
import json
import logging

from . import db
from .auth import Denied, Refused

log = logging.getLogger("kiln")
OLDEST = 300


def invoices(con, me):
    return con.execute("SELECT * FROM invoices WHERE studio = ? ORDER BY id", (me["studio"],)).fetchall()


def signed(key, at, body):
    return hmac.new(key, f"{at}.".encode() + body, hashlib.sha256).hexdigest()


def paid(con, key, body, header, now):
    """The header is `<seconds>,<signature>`. Each event counts once, and only for the full amount."""
    at, _, sent = header.partition(",")
    if not at.isdecimal() or not hmac.compare_digest(signed(key, at, body).encode(), sent.encode()):
        log.warning("a payment message with a wrong signature")
        raise Denied("Wrong signature.")
    if abs(now - int(at)) > OLDEST:
        raise Denied("Too old.")
    event = json.loads(body)
    with db.write(con):
        if con.execute("INSERT OR IGNORE INTO events VALUES(?)", (str(event["id"]),)).rowcount:
            row = (event["invoice"], event["cents"])
            if not con.execute("UPDATE invoices SET paid = 1 WHERE id = ? AND cents = ?", row).rowcount:
                raise Refused("There is no such invoice for that amount.")
