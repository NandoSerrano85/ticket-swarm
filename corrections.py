"""The `RULE:` lines of checkers and reviewers, and what is asked for on a pull request. The same one for three requests is
offered to the owner as a note. It reaches no card before they accept it. No model is used. Off unless a project's
harness.json says `"suggest_notes": true`. Points are compared as English.

  swarm suggestion                             the notes that wait for you
  swarm suggestion accept <project> <code>     owner only, with the code that the message shows
  swarm suggestion accept <project> "words"    owner only, in your own words
  swarm suggestion reject <project>            owner only
"""

import hashlib
import json
import re
import sys
import time

import gone
import lessons
import memory

ROWS, POINTS, REQUESTS, WEEK, ASKED = 300, 8, 3, 7 * 86400, 200

# ---------- the points of a text ----------
MARK = re.compile(r"^(?:[-*•+]|\(?\d{1,2}[.)]|\(?[a-z]\))[ \t]+")
PLACE = re.compile(  # "file:line" at the start, once or several times
    r"^(?:(?:in |and )?`?(?=[\w.@+()\[\]/-]*(?:[./]|file))[\w.@+()\[\]/-]+`?"
    r"(?: \(line \d+\)|(?::|#L| line |, line )(?:\d+|\?)(?:[-:]L?\d+)*`?)[ \t:,—–-]*)+",
    re.I,
)
PART = r"(?:[a-z]{1,20}\d{0,2}|[A-Z][a-z]{0,20}|[A-Z]{1,10}|\d{1,4})"  # of a part of a path
NAME = re.compile(r"(?=.*[a-z])(?=.*[A-Z])[A-Za-z_.]+\d{0,2}")  # a name in code


def plain(token):
    """Whether it is plainly a path or a name: every part is short and of ordinary words, and one of them is a word or the
    ending is known."""
    parts = token.split("/")
    known = re.search(lessons.FILE + "$", token, re.I)
    if known and NAME.fullmatch(parts[-1].rsplit(".", 1)[0]):  # such as OrderList.tsx
        parts.pop()
    ok = all(
        len(x) <= 60 and re.fullmatch(rf"\.?{PART}(?:[_.-]+{PART})*", x) and len(re.findall(r"[A-Z][a-z]", x)) < 2
        for x in parts
        if x
    )
    return bool(ok and (known or re.search(r"(?<![A-Za-z])[a-z]{3,}(?![A-Za-z])", token)))


def keys(m):
    """A long run of signs that may be a key. In doubt it is hidden: the owner is then asked for their own words."""
    token = m[0].rstrip(".")
    end = m[0][len(token) :]
    if plain(token) or NAME.fullmatch(token):
        return m[0]
    if "/" in token and len(token) >= 20:
        return "<key>" + end
    for rx, to in lessons.HIDE:
        if to == "<key>" and not rx.startswith("(?i)"):
            token = re.sub(rx, to, token)
    return token + end


# a host name. Of two parts with one of the last five endings, such as socket.io or request.app, it is a name in code
HOST = (
    r"(?i)\b(?:(?:[a-z0-9-]+\.)+(?:com|net|org|cloud|local|internal|corp)|(?:[a-z0-9-]+\.){2,}(?:io|dev|app|ai|co))"
    r"\b(?![\w(./])"
)


def hide(text):
    """The rules of lessons.HIDE for keys and addresses. Paths stay readable, and so do names in code."""
    text = re.sub(r"(?i)\b(authorization[ \t]*:[ \t]*(?:basic|bearer|token)?)[ \t]*\S+", r"\1 <key>", text)
    text = re.sub(r"(?i)((?:passw(?:or)?d|secret|token|api[_-]?key)[ \t]+)(?=\S*\d)\S+", r"\1<key>", text)
    for rx, to in lessons.HIDE:
        if to == "<path>" or (to == "<key>" and not rx.startswith("(?i)")):
            continue
        if rx.startswith(r"(?<!\w)@"):  # a handle. Without a dot it is a name in code, such as @login_required
            rx = r"(?<!\w)@\w[\w-]*\.[\w.-]+"
        if to == "<link>" and "[a-z]{2}" in rx:  # a host name. Without the two-letter endings, which `self.id` has too
            text = re.sub(r"[\w+/=.-]{12,}", keys, text)
            rx = HOST
        text = re.sub(rx, to, text)
    return text


def points(text):
    """[(point, whether it was cut)] of a text. Each line is one, outside code blocks and quoted lines."""
    text = re.sub(r"(?s)-----BEGIN .*?(?:-----END [^\n]*?-----|\Z)", "[hidden]", (text or "")[:20_000])
    out, fence = [], ""
    for line in text.split("\n"):
        line = PLACE.sub("", MARK.sub("", line.strip()[:2000]))  # a longer line is cut before any pattern sees it
        mark = line[:3]
        if mark in ("```", "~~~") and (fence == mark or not fence and mark[0] not in line[3:]):
            fence = "" if fence else mark
        elif not fence and not line.startswith(">"):
            point = memory.one_line(hide(MARK.sub("", line)))  # a list mark may follow a place
            if len(words(point)) > 2:
                out.append((memory.cut(point), len(point) > memory.LONG))
    return out[:POINTS]


# ---------- which points are the same ----------
TURNS = {  # words that turn a rule around. Two that do not have the same ones are never one
    "not": r"not|no|never|without|none|nothing|neither|nor|cannot|\w+n['’]t|missing|lacks?|lacking",
    **{w: w for w in "before after above below over under more less fewer first last up down off".split()},
    **{w: w + r"(?:s|ed)?" for w in ("allow", "enable", "disable", "start", "stop", "open", "close")},
    "true": "true",
    "false": "false",
    "forbid": "forbid(?:s|den)?",
}
TURNED = re.compile("|".join(rf"\b(?P<{k}>{rx})\b" for k, rx in TURNS.items()), re.I)
SAID = {"must", "may", "need"}  # words that only make a rule a rule
OWN, MORE = 5, 2  # times as many words have to be shared as are one side's own: if both have some, and if only one has


def words(text):
    """As lessons.words, and without a last `e`, so that "date" and "dates" are one word."""
    return {re.sub(r"(?<=\w{2})e$", "", w) for w in lessons.words(text)}


def features(text):
    """What is compared of a point, worked out once: its words, the words that turn it round, its numbers, and what each
    "not" or "no" is said of."""
    text = re.sub(rf"(?:(?:[\w.~@-]*/)+[\w.@-]*|{lessons.FILE})(?::\d+)*", " ", text, flags=re.I)
    turns, denied = set(), set()
    for m in TURNED.finditer(text):
        turns.add(m.lastgroup)
        if m.lastgroup == "not":  # the first telling word after it
            after = (words(w) - SAID for w in re.findall(r"[A-Za-z]+", text[m.end() : m.end() + 60]))
            denied |= next(filter(None, after), set())
    return frozenset(words(text) - SAID), frozenset(turns), frozenset(re.findall(r"\d+", text)), frozenset(denied)


def same(a, b):
    """The same turning words, numbers and denied words, and most of the other words. "The page fails when the name is empty"
    and "... when a link has expired" are two, and so are "can see orders" and "can see orders of other tenants". In doubt
    two."""
    x, y = a[0], b[0]
    shared, own, other = len(x & y), len(x - y), len(y - x)
    if a[1:] != b[1:] or 2 * shared <= max(len(x), len(y)):
        return False
    return shared >= (OWN if own and other else MORE) * max(own, other)


def code(note):
    """Twelve signs made from the words of a note, so that what is accepted is what was read."""
    return hashlib.sha256(note.encode()).hexdigest()[:12]


# ---------- keeping and asking ----------
def file(sw, project):
    return sw.home(project) / "corrections.json"


def read(sw, project):
    keys = ("item", "request", "source", "who", "text")
    try:
        rows = sw.load(file(sw, project), [])
        if not isinstance(rows, list):
            raise ValueError("no list")
    except ValueError:
        raise ValueError(f"{file(sw, project)} cannot be read. Delete it to start again") from None
    return [r for r in rows if isinstance(r, dict) and all(isinstance(r.get(k), str) for k in keys)]


def trouble(st, project, x):
    return lessons.trouble(st, x, f"{project}-corrections", f"{project}: corrections are not kept or suggested")


def keep(sw, st, project, p, item, e, source, texts):
    """Keep the points of [(who, text)] for an item. `source` is checker, review or comment."""
    try:
        if p.get("suggest_notes") is not True:
            return []
        rows = read(sw, project)
        have = {(r["item"], r["source"], r["text"]) for r in rows}
        # what was planned again after a failure, or in several parts, is still one request
        request = str(e.get("asked") or e.get("from") or item).removeprefix("retry-")
        for who, text in texts:
            for point, cut in points(text):
                if (item, source, point) not in have:
                    have.add((item, source, point))
                    row = {"item": item, "request": request, "source": source, "who": who, "at": int(time.time())}
                    rows.append({**row, "text": point, "cut": cut})
        sw.save(file(sw, project), rows[-ROWS:])
    except Exception as x:
        return trouble(st, project, x)
    return []


def grouped(project, rows):
    """The rows by point, the point of the most requests first."""
    ready = [{"project": project, "item": r["request"], "text": features(r["text"]), "r": r} for r in rows]
    return lessons.groups(ready, same)


def suggest(sw, st, project, now):
    """At most one a week, one at a time, and never the same one twice. The words to be saved are kept in state.json, so what
    the owner accepts is what they were shown. Nothing is grouped again while the file and the notes are as they were."""
    mine = st.setdefault("suggest", {}).get(project, {})
    if mine.get("open") or now - mine.get("at", 0) < WEEK:
        return []
    rows, asked = read(sw, project), mine.get("asked", [])
    notes = [n["note"] for n in memory.read(sw, project) if n["kept"] and n["by"] == "owner"]
    key = hashlib.sha256(json.dumps([rows, notes, asked]).encode()).hexdigest()[:16]
    if mine.get("seen") == key:
        return []
    st["suggest"][project] = mine = {**mine, "seen": key}
    known = None
    for g in grouped(project, rows):
        count = lessons.items(g)
        if count < REQUESTS:
            break
        known = known or [features(x) for x in (*asked, *notes)]
        if any(same(g[0]["text"], k) for k in known):
            continue
        note = memory.clean(g[0]["r"]["text"])  # nobody's words are preferred: the file that says whose is open
        mine["asked"] = [*asked, note][-ASKED:]
        if lessons.unsafe(note):
            st["digest"].append(
                f"🧯 {project}: a correction came up for {count} requests, and as a note it reads like one that weakens a "
                f'safeguard, so I do not suggest it. If it is right, save it yourself with `swarm remember {project} "..."`: {note}'
            )
            return []
        who = lambda r: r["who"] or r["source"]  # noqa: E731
        shown = [r["r"] for r in {r["r"]["item"]: r for r in g}.values()][:5]
        mine.update(
            at=int(now),
            open={
                "note": note,
                "count": count,
                "short": bool(g[0]["r"].get("cut") or re.search(r"<(?:key|address|link)>", note)),
                "quoted": [f'  "{r["text"]}" ({r["item"]}, {memory.one_line(who(r))})' for r in shown],
            },
        )
        return [offer(project, mine["open"])]
    return []


def offer(project, o):
    accept = f"swarm suggestion accept {project}"
    how = (
        f'The note is cut short or has parts hidden, so write it in your own words: `{accept} "your words"`.'
        if o["short"]
        else f'Save it with `{accept} {code(o["note"])}`, or in your own words: `{accept} "your words"`.'
    )
    return (
        f"📝 {project}: the same correction came up for {o['count']} requests.\n" + "\n".join(o["quoted"]) + "\n"
        f'Should every bot of {project} know this? The note would say: "{o["note"]}"\n'
        f"{how} Drop it with `swarm suggestion reject {project}`."
    )


def waiting(sw, st, project):
    """The suggestion that waits for the owner, if there is one and the project still asks for them."""
    p = sw.load(sw.home(project) / "harness.json", None)
    return st.get("suggest", {}).get(project, {}).get("open") if p and p.get("suggest_notes") is True else None


def progress(sw):
    """One line for each project that asks for suggestions: how far it is from the next one."""
    out = []
    for project, p in sw.projects().items():
        if p.get("suggest_notes") is not True:
            continue
        try:
            rows = read(sw, project)
        except ValueError as x:
            out.append(f"{project}: {x}")
            continue
        most = max(map(lessons.items, grouped(project, rows)), default=0)
        out.append(f"{project}: {len(rows)} kept, the most frequent one for {most} requests. It takes {REQUESTS}.")
    return out


def command(sw, st, a):
    open_ = {k: waiting(sw, st, k) for k in st.get("suggest", {}) if waiting(sw, st, k)}
    if not a:
        waits = "\n\n".join(offer(k, v) for k, v in open_.items())
        return print(waits or "\n".join(progress(sw)) or "No suggestion is waiting.")
    if a[0] not in ("accept", "reject") or len(a) < 2 or (a[0] == "reject" and len(a) > 2):
        sys.exit('use: swarm suggestion [accept <project> <code or "your words"> | reject <project>]')
    do, project = a[:2]
    if project not in open_:
        sys.exit(f"no suggestion is waiting for {project}")
    if do == "accept":
        o, said = open_[project], a[2:]
        if any(w.startswith("-") for w in said):
            sys.exit(
                '"swarm suggestion" has no options, so nothing that starts with a dash is taken. Leave the dash out. '
                "Nothing was saved"
            )
        if not said or len(said) == 1 and re.fullmatch("[0-9a-f]{4,}", said[0]):
            if o["short"] or said != [code(o["note"])]:
                sys.exit(
                    "Nothing was saved. Accept takes the code of what waits, or your own words:\n\n" + offer(project, o)
                )
            note = o["note"]
        else:
            note = memory.owners(said)
        memory.add(sw, project, [note], "owner", "you", kept=True)
        print(f'Saved for every bot that works on {project}: "{note}"')
    else:
        print("Nothing was saved.")
    del st["suggest"][project]["open"]


def tick(sw, st, now):
    said = []
    gone.prune(sw, st.get("suggest", {}))
    for project, p in sw.projects().items():
        if p.get("suggest_notes") is not True:
            st.get("suggest", {}).get(project, {}).pop("open", None)  # switched off: what waited is taken back
            continue
        try:
            said += suggest(sw, st, project, now)
            st["seen"].pop(f"{project}-corrections", None)
        except Exception as x:
            said += trouble(st, project, x)
    return said
