"""The pieces of a studio and their photos."""

import secrets

from . import db
from .auth import Refused

SORTS = {"title": "title, id", "newest": "id DESC", "glaze": "glaze, title, id"}
KINDS = {b"\x89PNG\r\n\x1a\n": ("png", "image/png"), b"\xff\xd8\xff": ("jpg", "image/jpeg")}
BIGGEST, MOST = 2_000_000, 500


def every(con, studio, sort="title"):
    order = SORTS.get(sort, SORTS["title"])
    return con.execute(f"SELECT * FROM pieces WHERE studio = ? ORDER BY {order}", (studio,)).fetchall()


def one(con, me, piece_id):
    found = con.execute("SELECT * FROM pieces WHERE id = ? AND studio = ?", (piece_id, me["studio"])).fetchone()
    if not found:
        raise Refused("There is no such piece.")
    return found


def add(con, me, title, glaze):
    if not title.strip() or len(title) > 100 or len(glaze) > 100:
        raise Refused("A piece needs a title. Titles and glazes have 100 characters at most.")
    with db.write(con):
        if con.execute("SELECT count(*) FROM pieces WHERE member = ?", (me["id"],)).fetchone()[0] >= MOST:
            raise Refused(f"You have {MOST} pieces already.")
        row = (me["studio"], me["id"], title.strip(), glaze.strip())
        return con.execute("INSERT INTO pieces(studio, member, title, glaze) VALUES(?, ?, ?, ?)", row).lastrowid


def put_photo(con, me, piece_id, data, folder):
    """Only the person who made the piece can add its photo. The file gets a name of ours, never one of theirs."""
    kind = next((k for start, k in KINDS.items() if data.startswith(start)), None)
    if not kind or len(data) > BIGGEST:
        raise Refused("A photo is a PNG or JPEG of 2 MB at most.")
    piece = one(con, me, piece_id)
    if piece["member"] != me["id"]:
        raise Refused("This is not your piece.")
    name = f"{secrets.token_hex(16)}.{kind[0]}"
    (folder / name).write_bytes(data)
    con.execute("UPDATE pieces SET photo = ? WHERE id = ?", (name, piece["id"]))
    if piece["photo"]:
        (folder / piece["photo"]).unlink(missing_ok=True)


def photo(con, me, piece_id, folder):
    """The photo as (type, bytes)."""
    piece = one(con, me, piece_id)
    if not piece["photo"]:
        raise Refused("There is no photo yet.")
    return dict(KINDS.values())[piece["photo"].rsplit(".", 1)[1]], (folder / piece["photo"]).read_bytes()
