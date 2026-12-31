"""Small faults put into the changed lines of risky paths, one at a time, to see if a test notices each.

Taking a whole change out, as steps.py does, shows that a test notices the change, and not that it notices a mistake in it.
Code cannot tell if a fault that nobody noticed matters, because some change nothing that anyone can see. The checker decides."""

import os
import re
import time

import security

USUAL, MOST = 10, 50  # faults for one change. Guesses, not findings
LONGEST = 600  # seconds for all of them together
WAIT = 10  # seconds that a command gets at least, because a fault can make it run for ever

STRING = r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\''
PYTHON = re.compile(r'"""[\s\S]*?"""|' + r"'''[\s\S]*?'''|" + STRING + r"|#[^\n]*")
C_LIKE = re.compile(r"//[^\n]*|/\*[\s\S]*?\*/|`(?:\\[\s\S]|[^`\\])*`|" + STRING)
KINDS = {".py": PYTHON}
KINDS.update(
    dict.fromkeys(
        ".js .jsx .mjs .cjs .ts .tsx .go .java .kt .swift .cs .rs .c .cc .cpp .php .scala .dart".split(), C_LIKE
    )
)
SAYS = re.compile(r"log|print|console|debug|trace|warn", re.I)  # what only says something is seldom tested
CALL = re.compile(r"(\s*)((?:await\s+)?[\w.]+)\(.*\)(;?)\s*")
SWAPS = [
    (r"(?<= )(===|==|<=|>=)(?= )", {"===": "!==", "==": "!=", "<=": "<", ">=": ">"}),
    (r"(?<= )(!==|!=|<|>)(?= )", {"!==": "===", "!=": "==", "<": "<=", ">": ">="}),
    (r"(&&|\|\|)", {"&&": "||", "||": "&&"}),
    (r"\b(and|or)\b(?= )", {"and": "or", "or": "and"}),
    (r"\b(not )", {"not ": ""}),
    (r"(?<![\w)\]])(!)(?=[\w(])", {"!": ""}),
    (r"\b(True|False|true|false)\b", {"True": "False", "False": "True", "true": "false", "false": "true"}),
    (r"(?<= )([+-])(?= )", {"+": "-", "-": "+"}),
    (r"(?<![\w.])(\d+)(?![\w.])", None),
]


def limit(p):
    """How many faults are tried on one change, or 0."""
    v = p.get("faults")
    if v is True:
        return USUAL
    return min(max(v, 0), MOST) if isinstance(v, int) else 0


def lines(sw, wt, base, f):
    """The numbers of the lines that are new or changed."""
    out = sw.git(wt, "diff", "-U0", "--no-color", "--no-ext-diff", base, "HEAD", "--", f).stdout
    for at, n in re.findall(r"^@@ -\S+ \+(\d+)(?:,(\d+))? @@", out, re.M):
        yield from range(int(at), int(at) + int(n or 1))


def faulty(line, code, before, python):
    """The same line with one small fault, or None. `code` is the line with blanks for all strings and comments, and `before`
    the line of code above it."""
    call = CALL.fullmatch(code)
    whole = code.count("(") == code.count(")") and not before.rstrip().endswith(
        ("(", "[", "{", ",", "\\") if python else ("(", "[", ",")
    )
    if call and whole and (python or call[3]) and not SAYS.search(call[2]):
        return call[1] + ("pass" if python else ";")
    for pattern, new in SWAPS:
        m = re.search(pattern, code)
        if m:
            return line[: m.start(1)] + (new[m[1]] if new else str(int(m[1]) + 1)) + line[m.end(1) :]
    return None


def find(text, suffix, numbers):
    """(line number, the line, the line with a fault): at most one for each line."""
    blank = KINDS[suffix].sub(lambda m: re.sub(r"[^\n]", " ", m[0]), text)
    old, code = text.split("\n"), blank.split("\n")
    for n in numbers:
        if n <= len(old) and code[n - 1].strip():
            before = next((x for x in reversed(code[: n - 1]) if x.strip()), "")
            new = faulty(old[n - 1], code[n - 1], before, suffix == ".py")
            if new is not None and new != old[n - 1]:
                yield n, old[n - 1], new


def spread(all_of_them, n):
    """n of them, from the first to the last."""
    return [all_of_them[k * len(all_of_them) // n] for k in range(n)] if len(all_of_them) > n else all_of_them


def put(path, text, was):
    """Newer by at least two seconds, else Python would take what it has compiled from the old text."""
    path.write_bytes(text.encode())
    now = max(time.time(), was + 2)
    os.utime(path, (now, now))


def check(sw, p, wt, base, files, took):
    """What the checker should know. `took` is each command that has just passed, and the seconds that it needed."""
    n, found, t0 = limit(p), [], time.time()
    for f in files if n else []:
        path = wt / f
        here = path.is_file() and path.resolve() == wt.resolve() / f  # never through a link to somewhere else
        if (
            here
            and path.suffix in KINDS
            and not security.TEST.search(f)
            and any(sw.within(f, a) for a in p.get("risky", []))
        ):
            try:
                text = path.read_bytes().decode()
            except UnicodeDecodeError:
                continue
            found += [(path, f, text, *x) for x in find(text, path.suffix, lines(sw, wt, base, f))]
    tried, missed = 0, []
    if found:
        with sw.steps.undone(sw, wt, base, []):
            for path, f, text, at, old, new in spread(found, n):
                if time.time() - t0 > LONGEST:
                    break
                rows, was = text.split("\n"), path.stat().st_mtime
                rows[at - 1] = new
                put(path, "\n".join(rows), was)
                noticed = any(sw.steps.probe(sw, c, wt, max(WAIT, 3 * secs)).returncode for c, secs in took.items())
                put(path, text, was)
                tried += 1
                if not noticed:
                    missed.append(f"{f}:{at}: `{old.strip()[:120]}` became `{new.strip()[:120]}`")
    if not missed:
        return []
    return [
        f"small faults were put into the changed lines, one at a time. The proof and the project's checks noticed {tried - len(missed)} of "
        f"{tried}, and not these. If one would do harm, a test is missing: fail the change and name that test. If it changes "
        "nothing that anyone can see, it is fine:\n  - " + "\n  - ".join(missed)
    ]
