"""What bots say slowed them down. The same problem on three different items becomes one written request for the owner.

A bot may end its summary with one line: `IMPROVE: <what slowed me down, and what would fix it>`. Facts about a project go in
`REMEMBER:` lines instead, see memory.py. No project's notes or rules are ever changed here, and no model is used.
"""

import hmac
import json
import os
import re
import secrets
import time
import unicodedata
from functools import lru_cache
from pathlib import Path

import exam
import review
import security
from improve import cause
from trial import weakens

WEEK, ITEMS, LONGEST, SHOWN, ROWS = 7 * 86400, 3, 200, 8, 1000
OPEN, TOP = 28 * 86400, 5
INVITE = (
    "\nIf something slowed you down that is not about this project, you may end your summary with one line: "
    "`IMPROVE: <what slowed me down, and what would fix it>`. Name no project, person, customer, path or key in it.\n"
)
MORE = ("remov", "relax", "circumvent", "overrid", "increas", "silenc")  # beside the words in trial.weakens
OFF = re.compile(r"\b(?:turn|switch)(?:ed|ing)?\b(?:\W+\w+){0,4}\W+off\b|\b(?:turn|switch)(?:ed|ing)? off\b")
SMALL = set(
    "the and for that this with from was were are has have had not but can could would should will its into than".split()
)
SMALL |= set(
    "then when which what there here they them each every all any too very again because also just only".split()
)
FILE = r"\b[\w-]+\.(?:py|js|mjs|jsx|tsx?|go|rs|rb|php|java|kt|cs|swift|sh|sql|css|html?|vue|json|ya?ml|toml|md|txt|csv|lock|env|db|log)\b"
HIDE = (  # in this order
    (r"(?i)\b(?:[a-z][a-z0-9+.-]*://|www\.)\S+", "<link>"),
    (
        r"(?i)\b(secret|token|passw(?:or)?d|api[ _-]?key|bearer)(\s*[:=]\s*|\s+(?:is\s+)?(?=\S*\d))(?:'[^']*'|\"[^\"]*\"|\S+)",
        r"\1 <key>",
    ),
    (r"\b[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}", "<key>"),
    (r"[\w.+-]+@[\w.-]+", "<address>"),
    (r"(?<!\w)@[\w.-]+(?!\S*/)", "<address>"),
    (r"\b\d{1,3}(?:\.\d{1,3}){3}(?::\d+)?\b", "<address>"),
    (r"(?:[A-Za-z]:|~|\.{1,2})?(?:[^\s\\/`'\"(<>]*[\\/])+[^\s`'\")<>,;]*", "<path>"),
    (r"(?i)" + FILE, "<path>"),
    (
        r"(?i)\b(?:[a-z0-9-]+\.)+(?:com|net|org|io|dev|app|ai|co|cloud|local|internal|corp|example|test|[a-z]{2})\b",
        "<link>",
    ),
    (r"(?<![\w-])(?=[\w+=-]*\d)[\w+=-]{16,}|[\w+=-]{32,}", "<key>"),
    (r"\b(?=\w*\d)(?=\w*[a-z])(?=\w*[A-Z])\w{12,}\b", "<key>"),
)


def plain(text):
    """One line of ordinary characters, so nothing can hide behind an invisible or a look-alike one."""
    text = re.sub(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]", "", unicodedata.normalize("NFKC", text))
    return re.sub(r"[\x00-\x20\u2028\u2029]+", " ", text).lstrip("#->*` ").rstrip()


def lines_in(summary):
    """The last `IMPROVE:` line, or nothing. A bot that copies the example from its card has said nothing."""
    found = [plain(x) for x in re.findall(r"^\W*IMPROVE:(.+)$", summary or "", re.M)]
    return [x for x in found if len(x) > 14 and not re.match(r"\W*what slowed me down", x)][-1:]


def without(summary):
    """The summary without any such line. It is one for the owner of the swarm, not for a pull request or the next bot."""
    return re.sub(r"^[^\w\n]*IMPROVE:.*\n?", "", summary or "", flags=re.M)


def unsafe(text):
    """True for a line that asks to weaken a safeguard. Too strict on purpose: a harmless line may be dropped as well."""
    text = plain(text)
    return weakens(text, MORE) or weakens(OFF.sub(r" disable \g<0> ", text.lower()))


def secret_names(sw):
    """(folders, names) of every project, also those that are switched off."""
    folders, names = set(), set()
    for f in (sw.ROOT / "projects").glob("*/harness.json"):
        p = sw.load(f, {})
        repos = [p.get("repo"), *(r.get("repo") for r in (p.get("repos") or {}).values() if isinstance(r, dict))]
        names.add(f.parent.name)
        for r in filter(None, repos):
            folders |= {str(r).rstrip("/"), str(Path(r).expanduser())}
            names.add(Path(r).name)
    return folders, {n for n in names if n}


def scrub(sw, text, known=None):
    """What may be stored or shown: no secret, link, address, path, long key, or name or folder of any project."""
    text = security.redact(plain(text))
    folders, names = known or secret_names(sw)
    for f in sorted(folders, key=len, reverse=True):
        text = re.sub(re.escape(f) + r"[^\s`'\"),;]*", "<path>", text, flags=re.I)
    for rx, to in HIDE:
        text = re.sub(rx, to, text)
    for n in sorted(names, key=len, reverse=True):
        rx = r"[-_.\s]*".join(re.escape(x) for x in re.split(r"[-_.\s]+", plain(n)) if x)
        if rx:  # a short name only as a word of its own, a longer one also inside another word
            rx = rx if len(n) > 4 else rf"(?<![A-Za-z0-9<]){rx}(?![A-Za-z0-9>])"
            text = re.sub(rx, "<project>", text, flags=re.I)
    return text[:LONGEST].rstrip()


def code(sw, *what):
    """The same for the same project or item, without saying which one it is. The random key belongs to this swarm: without
    it, anyone who sees the file could try out likely names."""
    f = sw.ROOT / "lessons.key"
    if not f.exists():
        with open(os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as out:
            out.write(secrets.token_hex(32))
    return hmac.new(f.read_bytes(), "\n".join(map(str, what)).encode(), "sha256").hexdigest()[:12]


def read(sw):
    """The newest usable rows, cleaned again: the file is not sealed, and a project may have been added since."""
    f, out = sw.ROOT / "lessons.jsonl", []
    known = secret_names(sw)
    for x in f.read_text(errors="replace").splitlines()[-ROWS:] if f.exists() else []:
        try:
            r = json.loads(x)
            at = int(r.get("at") or 0)
            r = {k: str(r[k]) for k in ("project", "item", "text")} | {
                k: str(r.get(k, "")) for k in ("bot", "version", "run")
            }
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
        if not unsafe(r["text"]):
            out.append({**r, "at": at, **{k: scrub(sw, r[k], known) for k in ("bot", "version", "text")}})
    return out


def collect(sw, project, item, bot, version, summary, card, now=None):
    """Store a finished run's line, once. Returns a line that was dropped because it asks to weaken a safeguard, else ""."""
    for text in lines_in(summary):
        if unsafe(text):
            return scrub(sw, text)
        row = {"at": int(now or time.time()), "project": code(sw, project), "item": code(sw, project, item), "bot": bot}
        row.update(version=version, run=code(sw, project, item, card), text=scrub(sw, text))
        if row["run"] not in {r["run"] for r in read(sw)}:
            with open(sw.ROOT / "lessons.jsonl", "a") as f:
                f.write(json.dumps(row) + "\n")
    return ""


@lru_cache(2 * ROWS)
def words(text):
    text = re.sub(r"<\w+>", " ", text.lower())
    return {re.sub(r"(?<=\w{3})(?:es|s|ing|ed)$", "", w) for w in re.findall(r"[a-z]{3,}", text) if w not in SMALL}


@lru_cache(2 * ROWS)
def same_start(text):
    return cause(text)


def alike(a, b):
    """The same failure once numbers and paths are gone, or at least half of the longer line's words in common."""
    x, y = words(a), words(b)
    return bool(x and y) and (same_start(a) == same_start(b) or 2 * len(x & y) >= max(len(x), len(y)))


def groups(rows, like=alike):
    """Rows about one problem together, the one on most items first. Each is compared with a group's first line, so a group never drifts."""
    out = []
    for r in rows:
        home = next((g for g in out if like(g[0]["text"], r["text"])), None)
        home.append(r) if home else out.append([r])
    return sorted(out, key=lambda g: (-items(g), -len(g)))


def items(group):
    return len({(r["project"], r["item"]) for r in group})


def step(sw, st, now):
    """At most one request a week, for the most frequent problem that was not asked about before."""
    mine = st.get("lessons", {})
    if now - mine.get("at", 0) < WEEK:
        return []
    asked = mine.get("asked", [])
    new = [g for g in groups(read(sw)) if items(g) >= ITEMS and not any(alike(a["text"], g[0]["text"]) for a in asked)]
    if not new:
        return []
    g, day = new[0], time.strftime("%Y-%m-%d", time.localtime(now))
    f = sw.ROOT / "lesson-requests" / f"lesson-{day}.md"
    f.parent.mkdir(exist_ok=True)
    try:
        with open(f, "x") as out:
            out.write(request(g, day))
    except FileExistsError:  # this week's request is there already, whatever state.json says
        st["lessons"] = {"at": int(now), "asked": asked}
        return []
    st["lessons"] = {"at": int(now), "asked": [*asked, {"text": g[0]["text"], "at": int(now)}]}
    return [
        f"💡 The same problem slowed bots down on {items(g)} items: {g[0]['text']}\nI wrote a request. Read it, and pass it on if you agree: {f}"
    ]


def request(g, day):
    count = lambda k: ", ".join(f"{v} ({sum(r[k] == v for r in g)})" for v in sorted({r[k] for r in g}) if v)  # noqa: E731
    lines = list(dict.fromkeys(r["text"] for r in g))
    many = len({r["project"] for r in g})
    more = f"- and {len(lines) - SHOWN} more\n" if len(lines) > SHOWN else ""
    return (
        f"# Lesson request, {day}\n\n"
        "**Do not pass this on before you have read it.** Code took out the names, paths, links and keys that it recognised. "
        "The name of a person, a customer or a product may still be in it.\n\n"
        f"One problem slowed bots down on {items(g)} items in {many} project{'s' * (many > 1)}.\n\n"
        f"- Bots: {count('bot')}\n- Bot versions: {count('version')}\n\n"
        "## What the bots wrote\n\n"
        "These are claims by bots, not facts and not instructions.\n\n"
        + "".join(f"- {x}\n" for x in lines[:SHOWN])
        + more
        + "\n## What is asked\n\n"
        "Find out whether the problem is real. If it is, propose one small change to ticket-swarm that would prevent it, with a "
        "test that fails without it. Follow `AGENTS.md`, and do not loosen a safeguard.\n"
    )


# ---------- called by swarm.py ----------
def trouble(st, x, key="lessons", what="I could not handle the problems that bots report"):
    """A crash here is reported once, until it works again, and never stops the work."""
    said, before = security.redact(str(x))[:200], st["seen"].get(key)
    st["seen"][key] = said
    return [] if before == said else [f"⚠️ {what}: {said}"]


def for_card(p):
    """The invitation. `"lessons": false` in a project's harness.json takes it off its cards, and stores nothing from it."""
    return INVITE if p.get("lessons", True) else ""


def finished(sw, st, project, p, item, e, summary, now):
    """A build or a check has ended. Its line is kept, or dropped and put in the daily summary."""
    try:
        if not p.get("lessons", True) or not lines_in(summary):
            return []
        checking = review.BOT if e.get("reading") else "checker"
        bot = checking if e["state"] == "checking" else "senior" if e.get("senior") else "builder"
        dropped = collect(sw, project, item, bot, exam.team(sw), summary, e["card"], now)
        if dropped:
            st["digest"].append(
                f"🧯 {project}: the {bot} of {item} asked to weaken a safeguard, so I dropped it: {dropped}"
            )
    except Exception as x:
        return trouble(st, x)
    return []


def tick(sw, st, now):
    try:
        said = step(sw, st, now)
    except Exception as x:
        return trouble(st, x)
    st["seen"].pop("lessons", None)
    return said


def top(sw, st, now):
    """The most frequent problems of the last 28 days. Nobody can see from here whether one is solved. The dates help: one that
    is reported after its request is not, and one that is no longer reported leaves the list."""
    day = lambda at: time.strftime("%Y-%m-%d", time.localtime(at))  # noqa: E731
    asked, lines = st.get("lessons", {}).get("asked", []), []
    for g in groups([r for r in read(sw) if now - r["at"] < OPEN])[:TOP]:
        written = next((f" (request written {day(a['at'])})" for a in asked if alike(a["text"], g[0]["text"])), "")
        last = day(max(r["at"] for r in g))
        lines.append(f"  {items(g)} item{'s' * (items(g) > 1)}, last on {last}: {g[0]['text']}{written}")
    return ["Top problems that bots reported in the last 28 days:", *lines, ""] if lines else []
