"""Who is signed in, and what they may do."""


class Denied(Exception):
    """Not signed in, or not allowed."""


def member(con, token):
    found = con.execute("SELECT * FROM members WHERE token = ?", (token,)).fetchone()
    if not found:
        raise Denied("Sign in first.")
    return found


def admin(con, token):
    me = member(con, token)
    if not me["admin"]:
        raise Denied("Only an admin can do this.")
    return me
