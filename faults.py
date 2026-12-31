"""Small faults put into the changed lines of risky paths, one at a time, to see if a test notices each.

Taking a whole change out, as steps.py does, shows that a test notices the change, and not that it notices a mistake in it.
All of this happens in a copy of the folder, which is thrown away. Code cannot tell if a fault that nobody noticed matters,
because some change nothing that anyone can see. So this rejects nothing: the checker hears of it."""

import ast
import re
import sys
import time
import warnings

import cleanup
import security

USUAL, MOST = 10, 50  # faults for one change. Guesses, not findings
LONGEST = 600  # seconds for all of it
WAIT = 10  # seconds that a command gets at least, because a fault can make it run for ever
LARGE = 300_000  # characters. A longer file was seldom written by hand

STRING, LETTER = r'"(?:\\.|[^"\\\n])*"', r"'(?:\\.[^'\n]*|[^'\\\n])'"
QUOTED, COMMENT = STRING + r"|'(?:\\.|[^'\\\n])*'", r"//[^\n]*|/\*[\s\S]*?\*/"
REGEX = r"(?<=[=(,:\[!&|?{};])[ \t]*/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[a-z]*"
JS, C = (
    "|".join((COMMENT, REGEX, r"`(?:\\[\s\S]|[^`\\])*`", QUOTED)),
    rf'R"\w*\([\s\S]*?\)\w*"|{COMMENT}|{STRING}|{LETTER}',
)
JAVA = rf'{COMMENT}|"""[\s\S]*?"""|{STRING}|{LETTER}'
TEXT = {  # what is not code, in each language that this knows
    ".py": r'"""[\s\S]*?"""|' + r"'''[\s\S]*?'''|" + QUOTED + r"|#[^\n]*",
    ".go": rf"{COMMENT}|`[^`]*`|{STRING}|{LETTER}",
    ".rs": rf'\br(#*)"[\s\S]*?"\1|{COMMENT}|"(?:\\[\s\S]|[^"\\])*"|{LETTER}',
    ".cs": rf'{COMMENT}|"""[\s\S]*?"""|\$?@\$?"(?:[^"]|"")*"|{STRING}|{LETTER}',
    **dict.fromkeys((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"), JS),
    **dict.fromkeys((".java", ".kt", ".kts"), JAVA),
    **dict.fromkeys((".c", ".h", ".cc", ".cpp", ".cxx", ".hpp"), C),
}
OPEN_END = (".go", ".kt", ".kts", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")  # needs no `;`

SAYS = {
    "log",
    "logger",
    "logging",
    "print",
    "println",
    "printf",
    "console",
    "debug",
    "trace",
    "warn",
    "warning",
    "warnings",
}
MESSAGE = re.compile(r"\s*(?:await\s+)?([\w.:]+)!?\(")
CALL = re.compile(r"(\s*)(?:await\s+)?([A-Za-z_]\w*(?:(?:\.|->|::|\?\.)\w+)*)\(.*\)\??\s*(;?)\s*")
WORDS = {
    "if",
    "for",
    "while",
    "switch",
    "return",
    "catch",
    "throw",
    "super",
    "this",
    "assert",
    "sizeof",
    "lock",
    "using",
}
# whether a file runs as a program or only gives its code to others, types, and text between tags
NEVER = re.compile(r"__name__|__main__|require\.main|import\.meta|^\s*(?:export\s+)?(?:type|interface)\b|</|/>")
COMPARE = [
    (r"(?<= )(===|==|<=|>=)(?= )", {"===": "!==", "==": "!=", "<=": "<", ">=": ">"}),
    (r"(?<= )(!==|!=|<|>)(?= )", {"!==": "===", "!=": "==", "<": "<=", ">": ">="}),
]
SUM = (r"(?<= )([+-])(?= )", {"+": "-", "-": "+"})
PYTHON = [
    *COMPARE,
    (r"\b(and|or)\b(?= )", {"and": "or", "or": "and"}),
    (r"\b(not )", {"not ": ""}),
    (r"\b(True|False)\b", {"True": "False", "False": "True"}),
    SUM,
]
OTHERS = [
    *COMPARE,
    (r"(?<=[^=(,|] )(?<!move )(&&|\|\|)(?= )", {"&&": "||", "||": "&&"}),
    (r"(?<![\w)\]])(!)(?=[\w(])", {"!": ""}),
    (r"\b(true|false)\b", {"true": "false", "false": "true"}),
    SUM,
]


def limit(p):
    """How many faults are tried on one change, or 0."""
    v = p.get("faults")
    return USUAL if v is True else min(max(v, 0), MOST) if isinstance(v, int) else 0


def for_builder(sw, p, it):
    if not limit(p) or not sw.overlaps(it["area"], p.get("risky", [])):
        return ""
    return (
        "\nPart of this is a risky path. Code will put small faults into your changed lines there, such as `<` for `<=` or a call "
        "left out, and tell the checker which ones no test noticed. So test each rule at its limits, and what must not happen.\n"
    )


def changed(sw, wt, base):
    """file -> the numbers of its new or changed lines. A file that was only moved has none."""
    options = ["-U0", "-M", "--no-color", "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/"]
    out, name, head = {}, "", True
    for ln in sw.git(wt, "-c", "core.quotePath=false", "diff", *options, base, "HEAD").stdout.split("\n"):
        if ln.startswith("diff --git "):
            head, name = True, ""
        elif head and ln.startswith("+++ b/"):
            name = ln[6:].rstrip("\t")
        m = name and re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", ln)
        if m:
            head = False
            out.setdefault(name, []).extend(range(int(m[1]), int(m[1]) + int(m[2] or 1)))
    return out


def blank(text, suffix, keep=""):
    """The same text with blanks for strings and comments, or only for comments."""
    hide = lambda m: m[0] if keep and not m[0].startswith(("#", "//", "/*")) else re.sub(r"[^\n]", " ", m[0])  # noqa: E731
    return re.sub(TEXT[suffix], hide, text)


def python_calls(text, lines):
    """The lines that are one whole call and nothing else, or None if this Python cannot read the file."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return None
    out = set()
    for x in ast.walk(tree):
        call = isinstance(x, ast.Expr) and (x.value.value if isinstance(x.value, ast.Await) else x.value)
        if isinstance(call, ast.Call) and x.lineno == x.end_lineno:
            line = lines[x.lineno - 1].encode()
            if not (line[: x.col_offset] + line[x.end_col_offset :]).strip():
                out.add(x.lineno)
    return out


def sure(text, code, suffix):
    """False if a quote was left over, or a template holds another one. Then text may be taken for code."""
    if any(x in code for x in ('"', "`", "/*", "*/")):
        return False
    templates = re.findall(r"`(?:\\[\s\S]|[^`\\])*`", text) if TEXT[suffix] == JS else []
    return all("}" in t[t.rfind("${") :] for t in templates if "${" in t)


def whole_call(code, before, after, suffix):
    """The line is one whole call that can be left out, in a language with braces."""
    m = CALL.fullmatch(code)
    if not m or m[2] in WORDS or suffix in (".h", ".hpp") or code.count("(") != code.count(")"):
        return False
    if m[3]:
        return not before or before[-1] in ";{}:"
    goes_on = re.search(r"[(\[,=+\-*/%&|<>?.^~!]$", before) or re.match(r"[.?:+\-*/%&|,)\]=<>]", after)
    return suffix in OPEN_END and not goes_on


def says(code):
    m = MESSAGE.match(code)
    names = re.split(r"[.:]+", m[1].lower()) if m else [""]
    return names[0] in SAYS or names[-1] in SAYS or names[0] == "self" and names[1:2] and names[1] in SAYS


def find(text, suffix, numbers):
    """(line number, the line, the line with a fault, both without comments): at most one for each line. None if this cannot be
    sure what is code."""
    code = blank(text, suffix) if len(text) <= LARGE else ""
    rows, codes = text.split("\n"), code.split("\n")
    calls = python_calls(text, codes) if suffix == ".py" and code else set()
    if not code and text or calls is None or suffix != ".py" and not sure(text, code, suffix):
        return None
    shown, out = blank(text, suffix, keep="strings").split("\n"), []
    full = [k for k, x in enumerate(codes) if x.strip()]
    place = {k: n for n, k in enumerate(full)}
    for k in sorted(n - 1 for n in numbers):
        if k not in place or NEVER.search(rows[k]) or says(codes[k]):
            continue
        n, line, c = place[k], rows[k], codes[k]
        before = codes[full[n - 1]].strip() if n else ""
        after = codes[full[n + 1]].strip() if n + 1 < len(full) else ""
        if k + 1 in calls or suffix != ".py" and whole_call(c, before, after, suffix):
            space = re.match(r"\s*", line)[0]
            new = "pass" if suffix == ".py" else ";"
            out.append((k + 1, line, space + new + "\r" * line.endswith("\r"), shown[k].strip(), new))
            continue
        for pattern, swap in PYTHON if suffix == ".py" else OTHERS:
            m = re.search(pattern, c)
            if m and swap is SUM[1] and (suffix == ".rs" or shown[k] != c):  # text, or Rust's `A + B` for types
                m = None
            if m:
                a, b = m.span(1)
                new = swap[m[1]]
                out.append(
                    (
                        k + 1,
                        line,
                        line[:a] + new + line[b:],
                        shown[k].strip(),
                        (shown[k][:a] + new + shown[k][b:]).strip(),
                    )
                )
                break
    return out


def spread(all_of_them, n):
    """n of them, from the first to the last."""
    last = len(all_of_them) - 1
    if last < n:
        return all_of_them
    return [all_of_them[round(k * last / (n - 1))] for k in range(n)] if n > 1 else [all_of_them[last // 2]]


def place(wt):
    return wt.with_name(wt.name + ".faults")


def drop(sw, p, wt):
    """The copy goes, and so does what still runs in it."""
    if place(wt).exists():
        cleanup.stop_processes(sw, place(wt))
        cleanup.drop_folder(sw, p, place(wt))


def others(sw, d, *more):
    """Files and folders that git does not know."""
    return set(sw.git(d, "ls-files", "-o", "--directory", "-z", *more).stdout.split("\0")) - {""}


def copy(sw, p, wt, sha):
    """A checkout of its own at the same commit, with the installed packages and all else that git ignores."""
    drop(sw, p, wt)
    to, by_folder = place(wt), {}
    r = sw.git(p["repo"], "-c", "core.hooksPath=/dev/null", "worktree", "add", "-q", "-f", "--detach", str(to), sha)
    if r.returncode:
        raise RuntimeError("could not copy the folder: " + r.stderr.strip()[-200:])
    for name in others(sw, wt, "-i", "--exclude-standard"):
        if not name.endswith("__pycache__/"):  # Python would take what it has compiled from the good code
            one = wt / name.rstrip("/")
            by_folder.setdefault((to / name.rstrip("/")).parent, []).append(str(one))
    how = ["cp", "-cRp"] if sys.platform == "darwin" else ["cp", "-a", "--reflink=auto"]  # shares the space if it can
    for folder, names in by_folder.items():
        folder.mkdir(parents=True, exist_ok=True)
        for k in range(0, len(names), 200):
            r = sw.sh([*how, *names[k : k + 200], str(folder)], timeout=LONGEST)
            if r.returncode:
                raise RuntimeError("could not copy the folder: " + r.stderr.strip()[-200:])
    return to


class Trial:
    """Runs the proof and the checks in the copy, and puts the copy back after each run."""

    def __init__(self, sw, p, wt):
        self.sw, self.t0, self.took = sw, time.time(), {}
        self.sha = sw.git(wt, "rev-parse", "HEAD").stdout.strip()
        self.dir = copy(sw, p, wt, self.sha)
        self.had = others(sw, self.dir)

    def left(self):
        return LONGEST - (time.time() - self.t0)

    def run(self, cmd):
        """`ok`, `failed`, `slow`, or `over` if the time for all of it is up."""
        left, t = self.left(), time.time()
        most = min(max(WAIT, 3 * self.took[cmd]) if cmd in self.took else self.sw.PROOF_TIMEOUT, self.sw.PROOF_TIMEOUT)
        if left <= 0:
            return "over"
        r = self.sw.steps.probe(self.sw, cmd, self.dir, min(most, left))
        if r.returncode == 124 and time.time() - t >= min(most, left):
            return "slow" if most < left else "over"
        self.took.setdefault(cmd, time.time() - t)
        return "failed" if r.returncode else "ok"

    def all(self):
        """What the first command says that does not pass."""
        got = next((x for x in map(self.run, list(self.took)) if x != "ok"), "ok")
        self.back()
        return got

    def back(self):
        # not `reset --hard`: if a command went to a branch, that would move the owner's branch
        r = self.sw.git(self.dir, "-c", "core.hooksPath=/dev/null", "checkout", "-q", "-f", "--detach", self.sha)
        if r.returncode:
            raise RuntimeError("could not put the copy back: " + r.stderr.strip()[-200:])
        for name in others(self.sw, self.dir) - self.had:
            self.sw.sh(["rm", "-rf", "--", str(self.dir / name.rstrip("/"))])

    def tries(self, f, text):
        """The fault is committed, because some checks fail for any edit that is not."""
        (self.dir / f).write_bytes(text.encode())
        who = ["-c", "user.name=swarm", "-c", "user.email=swarm@localhost", "-c", "commit.gpgsign=false"]
        r = self.sw.git(self.dir, *who, "-c", "core.hooksPath=/dev/null", "commit", "-q", "-a", "-m", "a small fault")
        if r.returncode:
            raise RuntimeError("could not commit a fault: " + (r.stderr or r.stdout).strip()[-200:])
        return self.all()


def look(sw, wt, base, files):
    """Every fault that could be tried, and the files that could not be read."""
    found, unread, lines = [], [], changed(sw, wt, base)
    for f in files:
        path = wt / f
        if (
            path.suffix not in TEXT
            or f not in lines
            or path.is_symlink()
            or not path.is_file()
            or security.TEST.search(f)
        ):
            continue
        try:
            text = path.read_bytes().decode()
            got = find(text, path.suffix, lines[f])
        except UnicodeDecodeError:
            got = None
        if got is None:
            unread.append(f)
        found += [(f, text, *x) for x in got or []]
    return found, unread


def attempt(sw, p, it, wt, base, files, n, out):
    found, out["unread"] = look(sw, wt, base, files)
    out["found"] = len(found)
    if not found:
        return
    t, seen = Trial(sw, p, wt), {}
    if t.run(it["proof"]) != "ok":
        out["why"] = "the proof does not pass in a copy of the folder, or takes too long"
        return
    for c in p.get("checks", []):
        if c != it["proof"] and t.run(c) != "ok":  # it depends on something else
            t.took.pop(c, None)
            out["unused"].append(c)
    t.back()
    for f, text, at, _, new, old_shown, new_shown in spread(found, n):
        rows = text.split("\n")
        rows[at - 1] = new
        got = t.tries(f, "\n".join(rows))
        if got == "over":
            out["why"] = "the time was up"
            break
        out["tried"] += 1
        out["noticed"] += got == "failed"
        out["slow"] += got == "slow"
        seen.setdefault(f, []).append(got)
        if got == "ok":
            out["missed"].append([f, at, old_shown[:120], new_shown[:120]])
    for f, results in seen.items():  # is this file used at all?
        if set(results) == {"ok"} and t.tries(f, "((( this is not code\n") == "ok":
            out["unused_files"].append(f)
    if out["noticed"] and t.all() == "failed":
        out["why"] = "the good code failed too after the faults, so some may only seem to be noticed"


def check(sw, p, it, wt, base, files):
    """(what the checker should know, the numbers). Nothing that goes wrong here may stop work that has passed."""
    n = limit(p)
    files = [f for f in files if any(sw.within(f, a) for a in p.get("risky", []))] if n else []
    if not files:
        return [], {}
    out = {k: 0 for k in ("found", "tried", "noticed", "slow")}
    out.update({k: [] for k in ("missed", "unused", "unused_files", "unread")}, why="")
    try:
        attempt(sw, p, it, wt, base, files, n, out)
    except Exception as x:
        out["why"] = f"it broke off: {type(x).__name__}: {x}"[:300]
    finally:
        try:
            drop(sw, p, wt)
        except Exception as x:  # the clean-up when the item is over tries again
            out["why"] = out["why"] or f"its copy could not be removed: {x}"[:300]
    return words(out), out


def words(o):
    say = []
    if o["missed"]:
        slow = f", {o['slow']} ran out of time" if o["slow"] else ""
        say.append(
            f"to test the tests, {o['tried']} small fault{'s were' if o['tried'] > 1 else ' was'} put into changed lines on risky "
            "paths, one at a time and in a copy: "
            f"{o['noticed']} made the proof or a check fail{slow}, and nothing noticed these. Look hardest at these lines, and try "
            "them yourself at their limits. A missed fault alone is no reason to fail the change, and some change nothing that "
            "anyone can see. If access, money or data would be at risk with it, fail the change and name the missing test. The code "
            "is quoted from the change:\n  - "
            + "\n  - ".join(f"{f}:{at}: `{a}` became `{b}`" for f, at, a, b in o["missed"])
        )
        if o["unused"]:
            say.append(
                "some of the project's checks could not be used, because they fail in the copy without a fault: "
                + "; ".join(x[:80] for x in o["unused"])
            )
    if o["unused_files"]:
        say.append(
            "nothing failed either when these files were broken completely, so no test here loads them, or the tests run code from "
            "another folder: " + ", ".join(o["unused_files"][:10])
        )
    if o["why"] or o["unread"]:
        why = [o["why"]] * bool(o["why"]) + ["not read: " + ", ".join(o["unread"][:5])] * bool(o["unread"])
        say.append("small faults, which test the tests, were not all tried. " + ". ".join(why))
    return say
