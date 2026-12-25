"""Passwords, sessions, invites and reset links. Of every token, only the hash is stored."""

import hashlib
import hmac
import logging
import secrets

from . import db

log = logging.getLogger("kiln")
DAY, HOUR = 86400, 3600
COST = {"n": 2**14, "r": 8, "p": 5}
SHORTEST, LONGEST = 12, 200


class Denied(Exception):
    """Not signed in, or not allowed."""


class Refused(Exception):
    """It cannot be done. The text is for the person."""


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, dklen=32, **COST).hex()


def lock(password):
    if not SHORTEST <= len(password) <= LONGEST:
        raise Refused(f"A password needs {SHORTEST} to {LONGEST} characters.")
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${scrypt(password, salt)}"


def fits(password, locked):
    salt, _, want = locked.partition("$")
    return hmac.compare_digest(scrypt(password[: LONGEST + 1], bytes.fromhex(salt)), want)


NOBODY = f"{'00' * 16}${'00' * 32}"  # checked when the address is unknown, so that takes just as long


def limit(con, what, most, seconds, now):
    """Counts this try, and refuses when there were too many."""
    with db.write(con):
        con.execute("DELETE FROM tries WHERE at < ?", (now - DAY,))
        n = con.execute("SELECT count(*) FROM tries WHERE what = ? AND at > ?", (what, now - seconds)).fetchone()[0]
        if n < most:
            con.execute("INSERT INTO tries VALUES(?, ?)", (what, now))
    if n >= most:
        raise Refused("Too many tries. Wait a while.")


def by_email(con, email):
    return con.execute("SELECT * FROM members WHERE email = ?", (email.strip().lower(),)).fetchone()


def sign_in(con, email, password, now):
    """Returns the token of a new session."""
    limit(con, "sign-in " + digest(email.strip().lower()), 10, HOUR, now)
    member = by_email(con, email)
    if not fits(password, member["password"] if member else NOBODY) or not member:
        log.warning("sign-in failed for member %s", member["id"] if member else "unknown")
        raise Denied("Wrong address or password.")
    token = secrets.token_urlsafe(32)
    con.execute("INSERT INTO sessions VALUES(?, ?, ?)", (digest(token), member["id"], now + DAY))
    return token


def who(con, token, now):
    """The member behind a session, or None."""
    return con.execute(
        "SELECT members.* FROM sessions JOIN members ON members.id = member WHERE token = ? AND until > ?",
        (digest(token), now),
    ).fetchone()


def sign_out(con, token):
    con.execute("DELETE FROM sessions WHERE token = ?", (digest(token),))


def ask_reset(con, email, mail, now):
    """Mails a link if the address is known. The answer is the same if it is not."""
    limit(con, "reset " + digest(email.strip().lower()), 3, HOUR, now)
    member = by_email(con, email)
    if member:
        token = secrets.token_urlsafe(32)
        con.execute(
            "UPDATE members SET reset = ?, reset_until = ? WHERE id = ?", (digest(token), now + HOUR, member["id"])
        )
        mail(member["email"], f"/reset#{token}")


def reset(con, email, token, password, now):
    """A link works once, for an hour. All sessions end."""
    locked = lock(password)
    with db.write(con):
        member = by_email(con, email)
        if not member or not member["reset"] or member["reset_until"] < now:
            raise Refused("This link no longer works.")
        if not hmac.compare_digest(digest(token), member["reset"]):
            raise Refused("This link no longer works.")
        con.execute("UPDATE members SET password = ?, reset = NULL WHERE id = ?", (locked, member["id"]))
        con.execute("DELETE FROM sessions WHERE member = ?", (member["id"],))
    log.info("password changed for member %s", member["id"])


def invite(con, me, now):
    token = secrets.token_urlsafe(32)
    con.execute("INSERT INTO invites VALUES(?, ?, ?)", (digest(token), me["studio"], now + 7 * DAY))
    return token


def join(con, form, now):
    """Turns an invite into a member of the studio that sent it. An invite works once."""
    locked, email, name = lock(form["password"]), form["email"].strip().lower(), form["name"].strip()
    if "@" not in email or not name or len(email) > 200 or len(name) > 100:
        raise Refused("Fill in your name and address.")
    with db.write(con):
        invited = (digest(form["invite"]), now)
        found = con.execute("SELECT studio FROM invites WHERE token = ? AND until > ?", invited).fetchone()
        if not found or by_email(con, email):
            raise Refused("This invite does not work for that address.")
        con.execute("DELETE FROM invites WHERE token = ?", invited[:1])
        con.execute(
            "INSERT INTO members(studio, email, name, admin, password) VALUES(?, ?, ?, 0, ?)",
            (found["studio"], email, name, locked),
        )
