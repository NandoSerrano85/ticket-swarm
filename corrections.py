"""What a checker or a reviewer failed, and what is asked for on a pull request. The same point for three requests is offered
to the owner as a note. It reaches no card before they accept it. No model is used.

  swarm suggestion                                  the notes that wait for you
  swarm suggestion accept <project> ["your words"]  owner only
  swarm suggestion reject <project>                 owner only
"""

import hashlib
import json
import re
import sys
import time

import lessons
import memory
import review

ROWS, POINTS, REQUESTS, WEEK, ASKED = 300, 8, 3, 7 * 86400, 200

# ---------- the points of a text ----------
ITEM = re.compile(r"^([ \t]*)(?:[-*•+]|\(?\d{1,2}[.)]|\(?[a-z]\))[ \t]+(.*)$")
HEADING = re.compile(r"^[ \t]*#{1,6}[ \t]*(.*)$")
TITLE = re.compile(r"^[ \t]*(?:finding|problem|issue)[ \t]*#?\d+\b[ \t]*[:.)—–-]*[ \t]*(.*)$", re.I)
NUMBERED = re.compile(r"^\d{1,2}[.)][ \t]+(.*)$")
LABEL = re.compile(
    r"^(file|place|location|line|input|what happens|happens|result|fix|smallest fix|why|problem|cause|expected|actual|"
    r"impact|evidence)\b[^:.]{0,20}:",
    re.I,
)
SKIP = re.compile(r"^[^\w\n]*(?:SECURITY|REMEMBER|IMPROVE|NOTE)\W*:")  # lines for the swarm, not findings
CHECKS = re.compile(r"\b(?:checked|tried|verified|tested|read|ran|confirmed|fine|good|ok|works)\b|\bi did\b", re.I)
FOUND = re.compile(r"\b(?:problems?|findings?|issues?|fail\w*|wrong|bugs?|broken)\b", re.I)
UNTESTED = re.compile(r"\bnot (?:checked|tried|verified|tested|run|read)\b", re.I)
TOLD = re.compile(  # a paragraph that says what was done
    r"^(?:(?:i|also)(?: have)?(?: also)? (?:checked|tried|verified|tested|read|ran|confirmed)\b|"
    r"(?:what i )?(?:checked|tried|verified|tested|read)[ \t]*[:—–])",
    re.I,
)
NOISE = re.compile(
    r"^(?:everything|all|the rest|the others?|all other|the)? ?(?:else |other )?(?:proofs?|tests?|checks?|rest|else)?"
    r"(?: all)? ?(?:pass(?:es|ed)?|(?:is|are|looks?) (?:fine|ok|good|correct|green))\W*$|^(?:i )?found \w+ "
    r"(?:problems?|issues?)\W*$|^the rest of the list is left out",
    re.I,
)
SMALL = re.compile(
    r"\*\*small\*\*|\[small\]|\(small\)|`small`|^\W{0,3}small(?:\*\*)?(?:[ \t]*:|[ \t]+[—–-][ \t])", re.I
)


def checks(line):
    """A heading or an introduction of what was looked at, and not of what was found."""
    return bool(UNTESTED.search(line) or CHECKS.search(line) and not FOUND.search(line))


def blocks(text):
    """The text cut into findings, each a list of lines. A list entry, a paragraph, or a numbered title with what is under
    it is one. What stands under a heading or an introduction that tells what was checked is left out."""
    out, cur, gap, code, fence = [], None, False, False, None
    under = intro = titled = False  # under a heading of checks, after such an introduction, below a title
    lines = text.split("\n")
    indent = min((len(m[1]) for m in map(ITEM.match, lines) if m), default=0)
    separated = any("-" in x and "|" in x and not x.strip(" \t|:-") for x in lines)

    def new(kind, line, skip):
        nonlocal cur
        cur = {"kind": kind, "lines": [line], "skip": skip or under}
        out.append(cur)

    for line in lines:
        mark = line.lstrip()[:3]
        if mark in ("```", "~~~") and fence in (None, mark):
            fence, gap, code = None if fence else mark, True, True
            continue
        if fence or line.lstrip().startswith((">", "|")) or separated and "|" in line or SKIP.match(line):
            continue
        plain = line.replace("**", "").strip()
        if not plain:
            gap = True
            continue
        head, item = HEADING.match(line), ITEM.match(line)
        words = head[1].replace("**", "").strip() if head else plain
        bold = re.fullmatch(r"\*\*[^*]+\*\*:?", line.strip())
        title = TITLE.match(words) or (head or bold) and NUMBERED.match(words)
        if title:
            under, intro, titled = False, False, True
            new("title", title[1], False)
        elif head:
            under, intro, titled, cur = checks(words), False, False, None
        elif titled and cur:
            cur["lines"].append(item[2] if item else plain)
        elif item and len(item[1]) <= indent:
            if cur and cur["kind"] == "para" and not code and (plain_end(cur) or len(cur["lines"][0].split()) <= 6):
                if plain_end(cur) or checks(cur["lines"][0]):  # it introduces the list
                    intro = checks(" ".join(cur["lines"]))
                    out.remove(cur)
                    cur = None
            label = LABEL.match(item[2].replace("**", ""))
            if (
                label
                and cur
                and (cur["kind"] == "numbered" or label[1].lower() not in cur.get("labels", {label[1].lower()}))
            ):
                cur["lines"].append(item[2])
                cur.setdefault("labels", set()).add(label[1].lower())
            else:
                numbered = re.match(r"[ \t]*\d", line)
                new("numbered" if numbered else "item", item[2], intro)
                if label:
                    cur["labels"] = {label[1].lower()}
        elif cur and (line[:1] in " \t" or not gap):  # it belongs to what is above
            cur["lines"].append(item[2] if item else plain)
        else:
            if cur and cur["kind"] != "para":
                intro = False  # the list that it introduced is over
            new("para", line.strip(), intro or bool(TOLD.match(plain)))
            intro = False
        gap, code = False, False
    return [b["lines"] for b in out if not b["skip"]]


def plain_end(block):
    return block["lines"][-1].replace("**", "").rstrip().endswith(":")


def hide(text):
    """The rules of lessons.HIDE for keys and addresses. Paths stay readable, and so do names in code."""
    text = re.sub(r"(?i)\b(authorization[ \t]*:[ \t]*(?:basic|bearer|token)?)[ \t]*\S+", r"\1 <key>", text)
    for rx, to in lessons.HIDE:
        if to == "<path>":
            continue
        if to == "<link>" and "[a-z]{2}" in rx:  # a host name. Without the two-letter endings, which `self.id` has too
            rx = r"(?i)\b(?:[a-z0-9-]+\.)+(?:com|net|org|io|dev|app|ai|co|cloud|local|internal|corp)\b(?![\w(./])"

        def put(m, to=to):
            name = re.match(r"/|\.[A-Za-z]{1,5}\b", m.string[m.end() :]) or re.fullmatch(
                r"[a-z0-9]+(?:_[a-z0-9]+)+", m[0]
            )
            return m[0] if to == "<key>" and name else m.expand(to)

        text = re.sub(rx, put, text)
    return text


def joined(lines):
    """One text. A title or a labelled line ends as a sentence, so that the first sentence is the first line."""
    out = lines[0].strip()
    for x in (x.strip() for x in lines[1:]):
        labelled = LABEL.match(x.replace("**", ""))
        out += ("." if labelled and not out.endswith((".", "!", "?", ":")) else "") + " " + x
    return out


def points(text):
    """[(point, whether it was cut)] of a verdict or a comment."""
    text = re.sub(r"(?s)-----BEGIN .*?(?:-----END [^\n]*?-----|\Z)", "[hidden]", text or "")
    out = []
    for lines in blocks(review.short(text)):
        point = joined(lines)[:2000]
        if SMALL.search(point) or re.match(r"\[[xX]\]", point):
            continue
        point = re.sub(r"^(?:\[ \][ \t]*)?(?:OUTSIDE[ \t]*:[ \t]*)?", "", point.replace("**", ""))
        line = memory.one_line(hide(point))
        if not NOISE.search(line) and compared(line):
            out.append((memory.cut(line), len(line) > memory.LONG))
    return out[:POINTS]


# ---------- which points are the same ----------
TURNS = {  # words that turn a finding around. Two that do not have the same ones are never one
    "not": r"not|no|never|without|none|nothing|neither|nor|cannot|\w+n['’]t|missing|lacks?|lacking",
    **{w: w for w in "before after above below over under more less fewer first last".split()},
}


def place_off(text):
    """Without the file and line that a finding starts with. A line number soon points elsewhere."""
    text = re.sub(r"^(?:file|place|location)[ \t]*:[ \t]*", "", text, flags=re.I)
    rx = r"^`?(?:[\w.@+()\[\]-]+/)*[\w.@+()\[\]-]*\.\w{1,8}`?(?::|#L| line )(?:\d+|\?)(?:[-:]L?\d+)*`?"
    return re.sub(r"^[.,:;—–\- ]+", "", re.sub(rx, "", text))


def compared(text):
    """What of a point is compared: its first sentence that says something, without paths."""
    text = re.sub(r"\b(e\.g|i\.e|etc)\.", r"\1", place_off(text))
    text = re.sub(rf"(?:(?:[\w.~@-]*/)+[\w.@-]*|{lessons.FILE})(?::\d+)*", " ", text, flags=re.I).replace("`", " ")
    for sentence in re.split(r"(?<=[.!?]) +", text):
        sentence = sentence.strip(" .,:;—–-")
        label = LABEL.match(sentence)
        if label:
            if label[1].lower() not in ("what happens", "happens", "problem"):
                continue
            sentence = sentence[label.end() :].strip()
        if len(words(sentence)) > 2:
            return sentence
    return ""


def words(text):
    """As lessons.words, and without a last `e`, so that "date" and "dates" are one word."""
    return {re.sub(r"(?<=\w{2})e$", "", w) for w in lessons.words(text)}


def turns(text):
    return {k for k, rx in TURNS.items() if re.search(rf"\b(?:{rx})\b", text, re.I)}


def same(a, b):
    """More than half of the words, and not one or two words swapped for as many others: "the customer name is empty" and
    "the customer email is empty" are two problems. In doubt they are two."""
    x, y = words(a), words(b)
    swapped = len(x - y) == len(y - x) and len(x - y) in (1, 2)
    return turns(a) == turns(b) and not swapped and 2 * len(x & y) > max(len(x), len(y))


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
        if not p.get("lessons", True):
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
    known = [compared(x) for x in (*asked, *notes)]
    ready = [
        {
            "project": project,
            "item": r["request"],
            "on": r["item"],
            "said": r["text"],
            "text": compared(r["text"]),
            "r": r,
        }
        for r in rows
    ]
    for g in lessons.groups([r for r in ready if r["text"]], same):
        count = lessons.items(g)
        if count < REQUESTS:
            break
        if any(same(g[0]["text"], k) for k in known):
            continue
        note = memory.clean(place_off(g[0]["said"]))  # nobody's words are preferred: the file that says whose is open
        mine["asked"] = [*asked, note][-ASKED:]
        if lessons.unsafe(note):
            st["digest"].append(
                f"🧯 {project}: a correction came up for {count} requests, and as a note it reads like one that weakens a "
                f'safeguard, so I do not suggest it. If it is right, save it yourself with `swarm remember {project} "..."`: {note}'
            )
            return []
        who = lambda r: r["who"] or r["source"]  # noqa: E731
        shown = list({r["item"]: r for r in g}.values())[:5]
        mine.update(
            at=int(now),
            open={
                "note": note,
                "count": count,
                "short": bool(g[0]["r"].get("cut") or re.search(r"<(?:key|address|link)>", note)),
                "quoted": [f'  "{r["said"]}" ({r["on"]}, {memory.one_line(who(r["r"]))})' for r in shown],
            },
        )
        return [offer(project, mine["open"])]
    return []


def offer(project, o):
    accept = f"`swarm suggestion accept {project}`"
    how = (
        f'The note is cut short or has parts hidden, so write it in your own words: {accept[:-1]} "your words"`.'
        if o["short"]
        else f"Save it with {accept}, or put your own words after that."
    )
    return (
        f"📝 {project}: the same correction came up for {o['count']} requests.\n" + "\n".join(o["quoted"]) + "\n"
        f'Should every bot of {project} know this? The note would say: "{o["note"]}"\n'
        f"{how} Drop it with `swarm suggestion reject {project}`."
    )


def waiting(sw, st, project):
    """The suggestion that waits for the owner, if there is one and the project still keeps corrections."""
    p = sw.load(sw.home(project) / "harness.json", None)
    return st.get("suggest", {}).get(project, {}).get("open") if p and p.get("lessons", True) else None


def command(sw, st, a):
    open_ = {k: waiting(sw, st, k) for k in st.get("suggest", {}) if waiting(sw, st, k)}
    if not a:
        return print("\n\n".join(offer(k, v) for k, v in open_.items()) or "No suggestion is waiting.")
    if a[0] not in ("accept", "reject") or len(a) < 2 or (a[0] == "reject" and len(a) > 2):
        sys.exit('use: swarm suggestion [accept <project> ["your words"] | reject <project>]')
    do, project = a[:2]
    if project not in open_:
        sys.exit(f"no suggestion is waiting for {project}")
    if do == "accept":
        if any(w.startswith("-") for w in a[2:]):
            sys.exit(
                'put your words in quotes. A word that starts with a dash is refused: "swarm suggestion" has no options'
            )
        note = memory.owners(a[2:]) if a[2:] else open_[project]["note"]
        memory.add(sw, project, [note], "owner", "you", kept=True)
        print(f'Saved for every bot that works on {project}: "{note}"')
    else:
        print("Nothing was saved.")
    del st["suggest"][project]["open"]


def tick(sw, st, now):
    said = []
    for project, p in sw.projects().items():
        if not p.get("lessons", True):
            st.get("suggest", {}).get(project, {}).pop("open", None)  # switched off: what waited is taken back
            continue
        try:
            said += suggest(sw, st, project, now)
            st["seen"].pop(f"{project}-corrections", None)
        except Exception as x:
            said += trouble(st, project, x)
    return said
