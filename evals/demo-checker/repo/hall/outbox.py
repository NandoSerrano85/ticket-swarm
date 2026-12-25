"""Messages to members. They are kept here until they are sent."""


def put(con, member_id, text):
    con.execute("INSERT INTO messages(member, text) VALUES(?, ?)", (member_id, text))


def flush(con, send):
    """Calls send(member_id, text) for every message that waits, oldest first. Returns how many were sent."""
    waiting = con.execute("SELECT * FROM messages WHERE sent = 0 ORDER BY id").fetchall()
    for m in waiting:
        send(m["member"], m["text"])
        con.execute("UPDATE messages SET sent = 1 WHERE id = ?", (m["id"],))
    return len(waiting)
