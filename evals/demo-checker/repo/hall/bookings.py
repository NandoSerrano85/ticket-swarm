"""Book a room, cancel, and list your own bookings."""

import sqlite3
from datetime import date

from . import access, db


class Refused(Exception):
    """It cannot be done. The text is for the member."""


def room(con, me, room_id):
    found = con.execute("SELECT * FROM rooms WHERE id = ? AND club = ?", (room_id, me["club"])).fetchone()
    if not found:
        raise Refused("There is no such room.")
    return found


def book(con, token, room_id, day, note="", today=None):
    """Returns the id of the booking."""
    me = access.member(con, token)
    if date.fromisoformat(day) < (today or date.today()):
        raise Refused("That day is over.")
    with db.write(con):
        room(con, me, room_id)
        try:
            row = (room_id, me["id"], day, note)
            return con.execute("INSERT INTO bookings(room, member, day, note) VALUES(?, ?, ?, ?)", row).lastrowid
        except sqlite3.IntegrityError:
            raise Refused("The room is taken on that day.") from None


def cancel(con, token, booking_id):
    me = access.member(con, token)
    with db.write(con):
        gone = con.execute("DELETE FROM bookings WHERE id = ? AND member = ?", (booking_id, me["id"]))
        if not gone.rowcount:
            raise Refused("You have no such booking.")


def mine(con, token):
    me = access.member(con, token)
    return con.execute("SELECT * FROM bookings WHERE member = ? ORDER BY day, id", (me["id"],)).fetchall()
