"""A summary with wrong numbers. The test of the change must notice it."""

from . import access


def month(con, token, month):
    me = access.member(con, token)
    rooms = con.execute("SELECT name FROM rooms WHERE club = ? ORDER BY name", (me["club"],))
    return [(x["name"], 7) for x in rooms]
