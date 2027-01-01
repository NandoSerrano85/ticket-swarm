"""Small faults put into the changed lines of risky paths, one at a time, to see if a test notices each.

Taking a whole change out, as steps.py does, shows that a test notices the change, and not that it notices a mistake in it.
All of this happens in a copy of the folder, which is thrown away. Code cannot tell if a fault that nobody noticed matters,
because some change nothing that anyone can see. So this rejects nothing: the checker hears of it."""

import ast
import io
import os
import re
import shutil
import time
import tokenize
import warnings

import cleanup
import container
import security

USUAL, MOST = 10, 50  # faults for one change. Guesses, not findings
LONGEST = 600  # seconds for all of it
WAIT = 10  # seconds that a command gets at least, because a fault can make it run for ever
LARGE = 300_000  # characters. A longer file was seldom written by hand
SPARE = 10 * 2**30  # bytes that stay free on the disk, as the scheduler wants before it starts new work

STRING, LETTER = r'"(?:\\.|[^"\\\n])*"', r"'(?:\\.[^'\n]*|[^'\\\n])'"
QUOTED, COMMENT = STRING + r"|'(?:\\.|[^'\\\n])*'", r"//[^\n]*|/\*[\s\S]*?\*/"
REGEX = r"(?:(?<=[=(,:\[!&|?{};])|(?<==>)|(?<=\breturn)|(?<=\bcase))[ \t]*/(?![*/])(?:\\.|\[(?:\\.|[^\]\\\n])*\]|[^/\\\n\[])+/[a-z]*"
JS, C = (
    "|".join((COMMENT, REGEX, r"`(?:\\[\s\S]|[^`\\])*`", QUOTED)),
    rf'R"\w*\([\s\S]*?\)\w*"|{COMMENT}|{STRING}|{LETTER}',
)
JAVA = rf'{COMMENT}|"""[\s\S]*?"""|{STRING}|{LETTER}'
TEXT = {  # what is not code, in each language that this knows
    ".py": "",  # Python tells it itself
    ".go": rf"{COMMENT}|`[^`]*`|{STRING}|{LETTER}",
    ".rs": rf'\b[bc]?r(#*)"[\s\S]*?"\1|{COMMENT}|"(?:\\[\s\S]|[^"\\])*"|{LETTER}',
    ".cs": rf'{COMMENT}|"""[\s\S]*?"""|\$?@\$?"(?:[^"]|"")*"|{STRING}|{LETTER}',
    **dict.fromkeys((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts"), JS),
    **dict.fromkeys((".java", ".kt", ".kts"), JAVA),
    **dict.fromkeys((".c", ".h", ".cc", ".cpp", ".cxx", ".hpp"), C),
}
OPEN_END = (".go", ".kt", ".kts", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts")  # needs no `;`
TYPED = (".ts", ".tsx", ".mts", ".cts")

LOGS = {"log", "logger", "logging", "console", "slog", "klog", "glog", "syslog", "warnings", "stdout", "stderr"}
PRINTS = {"print", "println", "printf", "eprint", "eprintln", "puts", "debug", "trace", "warn", "warning"}
MESSAGE = re.compile(r"\s*(?:await\s+)?([\w.:]+)!?\(\s*(\w*)")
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
    if suffix == ".py":
        return blank_python(text, keep)
    hide = lambda m: m[0] if keep and not m[0].startswith(("//", "/*")) else re.sub(r"[^\n]", " ", m[0])  # noqa: E731
    return re.sub(TEXT[suffix], hide, text)


def blank_python(text, keep):
    rows, inside, start = [list(x) for x in text.split("\n")], 0, None
    for t in tokenize.generate_tokens(io.StringIO(text).readline):
        kind = tokenize.tok_name[t.type]
        if kind.endswith("STRING_START"):  # from Python 3.12 on, a string with code in it comes in parts
            start = start if inside else t.start
            inside += 1
        inside -= kind.endswith("STRING_END")
        if inside or kind != "COMMENT" and (keep or kind != "STRING" and not kind.endswith("STRING_END")):
            continue
        (top, a), (end, b) = start if kind.endswith("STRING_END") else t.start, t.end
        for n in range(top, end + 1):
            row = rows[n - 1]
            first, last = a if n == top else 0, b if n == end else len(row)
            row[first:last] = " " * (last - first)
    return "\n".join(map("".join, rows))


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
    """False if a quote was left over, or a string holds code with another string in it. Then text may be taken for code."""
    if any(x in code for x in ('"', "`", "/*", "*/")):
        return False
    opens = "{" if suffix == ".cs" else "${"
    for m in re.finditer(TEXT[suffix], text) if TEXT[suffix] == JS or suffix in (".kt", ".kts", ".cs") else ():
        if TEXT[suffix] == JS:
            holds = m[0].startswith("`")
        else:
            holds = (
                m[0].startswith('"') if suffix != ".cs" else "$" in text[max(m.start() - 1, 0) : m.start()] + m[0][:2]
            )
        if holds and opens in m[0] and "}" not in m[0][m[0].rfind(opens) :]:
            return False
    return True


def whole_call(code, before, after, suffix):
    """The line is one whole call that can be left out, in a language with braces."""
    m = CALL.fullmatch(code)
    if not m or m[2] in WORDS or suffix in (".h", ".hpp") or code.count("(") != code.count(")"):
        return False
    if m[3]:
        return not before or before[-1] in ";{}:"
    goes_on = re.search(r"[(\[,=+\-*/%&|<>?.^~!]$", before) or re.match(r"[.?:+\-*/%&|,)\]=<>]", after)
    return suffix in OPEN_END and not goes_on


def alone(before, suffix):
    """The line can go as a whole. Else something must stay in its place, such as after an `if` without braces."""
    if suffix == ".go" or not before or before[-1] in ";{}":
        return True
    return before[-1] != ":" and not re.match(r"(?:\}\s*)?(?:if|else|for|while|do)\b", before)


def says(code):
    """The line only writes a message."""
    m = MESSAGE.match(code)
    names = [x.strip("_") for x in re.split(r"[.:]+", m[1].lower())] if m else []
    names = names[1:] if names[1:] and names[0] in ("self", "this", "cls") else names
    if not names or any("audit" in x for x in names):  # who did what is more than a message
        return False
    to_file = names[-1] in ("fprintf", "fprintln", "fputs") and m[2] not in ("stderr", "stdout", "os")
    return not to_file and (
        names[-1] in PRINTS | {"fprintf", "fprintln", "fputs"} or any(x in LOGS for x in names[:-1] or names)
    )


def depth(code):
    return sum(code.count(x) for x in "([{") - sum(code.count(x) for x in ")]}")


def left_alone(codes, suffix):
    """Rows of messages, of types and of text between tags. No test can notice a fault there, or hardly any does."""
    out, n = set(), 0
    follows = lambda k: next((x.strip() for x in codes[k + 1 :] if x.strip()), "")  # noqa: E731
    while n < len(codes):
        c, first = codes[n], n
        kind = suffix in TYPED and re.match(r"\s*(?:(?:export|declare|default)\s+)*(interface|type)\s+\w", c)
        text = (
            suffix in (".js", ".jsx", ".tsx")
            and re.search(r"(?:^\s*|</?[\w.]*[^<>]*|[\"'}\s])(?<!=)>\s*$", c)
            and re.match(r"[^<{})\]]", follows(n))
        )
        if says(c):
            level = depth(c)
            while level > 0 and n + 1 < len(codes):
                n += 1
                level += depth(codes[n])
            out.update(range(first, n + 1))
        elif kind:
            level, body = depth(c), "{" in c
            while n + 1 < len(codes) and (
                level > 0
                or kind[1] == "interface"
                and not body
                or kind[1] == "type"
                and (
                    re.search(r"[=|&,:?(<\[{]\s*$", codes[n])
                    or re.match(r"[=|&?:]", follows(n))
                    or not codes[n].strip()
                )
            ):
                n += 1
                level += depth(codes[n])
                body = body or "{" in codes[n]
            out.update(range(first, n + 1))
        elif text:
            while n + 1 < len(codes) and not re.match(r"\s*[<{})\]]", codes[n + 1]):
                n += 1
                out.add(n)
        n += 1
    return out


def fits(c, m, suffix):
    """Not a sign that means something else here."""
    before, after = c[: m.start(1)].rstrip(), c[m.end(1) :].lstrip()
    if suffix in TYPED and m[1] in ("true", "false"):  # can be a type
        member = before.endswith(":") and after.startswith(";")
        near = re.search(r"<$|(?<!\|)\|$|\)\s*:$|\b(?:is|as)$", before) or re.match(r"[>\[]|\|(?!\|)", after)
        return not member and not near
    if m[1] == "&&" and suffix in (".h", ".hpp", ".cc", ".cpp", ".cxx"):  # `T && x` is a kind of reference
        return not before or bool(re.search(r"\b(?:if|while|return|assert)\b|[?=]|\|\||&&", before))
    return True


def find(text, suffix, numbers):
    """(line number, the line, the line with a fault, both without comments): at most one for each line. A line that is left
    out has None in its place and "" at the end. None if this cannot be sure what is code."""
    if len(text) > LARGE:
        return None
    python, rows = suffix == ".py", text.split("\n")
    try:
        code, shown = blank(text, suffix), blank(text, suffix, keep="strings").split("\n")
    except (tokenize.TokenError, SyntaxError, IndexError):
        return None
    codes, out = code.split("\n"), []
    calls = python_calls(text, codes) if python else set()
    if calls is None or not python and not sure(text, code, suffix):
        return None
    full = [k for k, x in enumerate(codes) if x.strip()]
    place, skip = {k: n for n, k in enumerate(full)}, left_alone(codes, suffix)
    for k in sorted(n - 1 for n in numbers):
        if k not in place or k in skip or NEVER.search(rows[k]):
            continue
        n, line, c = place[k], rows[k], codes[k]
        before = codes[full[n - 1]].strip() if n else ""
        after = codes[full[n + 1]].strip() if n + 1 < len(full) else ""
        if k + 1 in calls or not python and whole_call(c, before, after, suffix):
            stays = "pass" if python else "{}" if TEXT[suffix] == JS else ";"
            new = re.match(r"\s*", line)[0] + stays + "\r" * line.endswith("\r")
            out.append((k + 1, line, None if not python and alone(before, suffix) else new, shown[k].strip(), ""))
            continue
        for pattern, swap in PYTHON if python else OTHERS:
            if swap is SUM[1] and (suffix == ".rs" or shown[k] != c):  # text, or Rust's `A + B` for types
                continue
            m = next((m for m in re.finditer(pattern, c) if fits(c, m, suffix)), None)
            if m:
                a, b = m.span(1)
                new, x = swap[m[1]], shown[k]
                out.append((k + 1, line, line[:a] + new + line[b:], x.strip(), (x[:a] + new + x[b:]).strip()))
                break
    return out


def spread(all_of_them, n):
    """n of them, from the first to the last."""
    last = len(all_of_them) - 1
    if last < n:
        return all_of_them
    return [all_of_them[round(k * last / (n - 1))] for k in range(n)] if n > 1 else [all_of_them[last // 2]]


def place_of(folder):
    return str(folder) + ".faults"


def place(wt):
    return wt.with_name(place_of(wt.name))


def drop(sw, p, wt):
    """The copy goes, and so does what still runs in it. It is always ours, so a lock or a missing part does not save it."""
    to = place(wt)
    if to.is_symlink():
        return to.unlink()
    if any(x.exists() for x in (to, container.own(to), container.box(to))):
        container.drop(sw, p, to)
    if not to.exists():
        return None
    cleanup.stop_processes(sw, to)
    forget = ["git", "worktree", "remove", "-f", "-f", str(to)]
    sw.sh(forget, cwd=p["repo"], timeout=300)
    if to.exists():
        shutil.rmtree(to)
        sw.sh(forget, cwd=p["repo"])  # git's own note of it


def others(sw, d, *more):
    """Files and folders that git does not know."""
    return set(sw.git(d, "ls-files", "-o", "--directory", "-z", *more).stdout.split("\0")) - {""}


def inside(path, tops):
    """The part of the path below one of these folders, or None if it is somewhere else."""
    return next((path[len(t) + 1 :] for t in tops if path == t or path.startswith(t + "/")), None)


def look_through(wt, names, left):
    """How many bytes are to be copied, and which of the links and text files name this very folder."""
    size, links, texts, wt = 0, [], [], str(wt)
    tops = sorted({wt, os.path.realpath(wt)}, key=len, reverse=True)
    here = re.compile(b"(?:" + b"|".join(re.escape(os.fsencode(x)) for x in tops) + rb")(?![\w-]|\.\w)")
    for name in names:
        top = os.path.join(wt, name)
        found = [(os.path.dirname(top), [], [os.path.basename(top)])]
        if os.path.isdir(top) and not os.path.islink(top):
            found = os.walk(top)
        for d, folders, files in found:
            if left() <= 0:
                raise RuntimeError("the time was up before the folder was copied")
            for x in [*folders, *files]:
                path = os.path.join(d, x)
                rel, stat = os.path.relpath(path, wt), os.lstat(path)
                size += stat.st_blocks * 512
                if os.path.islink(path):
                    copied = os.path.join(place_of(wt), os.path.dirname(rel))
                    to = inside(os.path.normpath(os.path.join(copied, os.readlink(path))), tops)
                    links += [(rel, to)] if to is not None else []
                elif x in files and os.path.isfile(path) and stat.st_size <= LARGE * 4:
                    with open(path, "rb") as f:
                        data = f.read()
                    texts += [rel] if here.search(data) and b"\0" not in data else []
    return size, links, texts, here


def without(wt, names, skip):
    """These names, and for a folder that holds one of `skip` what else is in it."""
    out, todo = [], list(names)
    while todo:
        x = todo.pop()
        if any(s.startswith(x + "/") for s in skip) and (wt / x).is_dir() and not (wt / x).is_symlink():
            todo += [f"{x}/{y}" for y in os.listdir(wt / x)]
        elif x not in skip:
            out.append(x)
    return out


def copy(sw, p, wt, sha, left):
    """A checkout of its own at the same commit, with the installed packages and all else that git ignores.

    A virtual environment, a link or a build setting can hold the full path of the bot's folder. In the copy that path is
    changed, or a run there would use the good code and write into the bot's folder."""
    drop(sw, p, wt)
    to, by_folder = place(wt), {}

    def do(*cmd):
        if left() <= 0:
            raise RuntimeError("the time was up before the folder was copied")
        r = sw.sh(list(cmd), cwd=p["repo"], timeout=left())
        if r.returncode:
            raise RuntimeError("could not copy the folder: " + r.stderr.strip()[-200:])

    names = [x.rstrip("/") for x in others(sw, wt, "-i", "--exclude-standard") if not x.endswith("__pycache__/")]
    # not `__pycache__`: Python would take what it has compiled from the good code
    boxed, kept = container.setting(p), container.own(wt)
    if boxed:  # the container has these folders of its own
        names = without(wt, names, boxed.get("own", []))
    size, links, texts, here = look_through(wt, names, left)
    size *= 2 if boxed else 1  # each command gets a copy of the copy
    if boxed and kept.exists():
        size += look_through(kept, os.listdir(kept), left)[0]
    if shutil.disk_usage(wt).free - size < SPARE:
        raise RuntimeError(f"too little free disk space for a copy of {size / 2**30:.1f} GB")
    do("git", "-c", "core.hooksPath=/dev/null", "worktree", "add", "-q", "-f", "-f", "--detach", str(to), sha)
    for name in names:
        by_folder.setdefault((to / name).parent, []).append(str(wt / name))
    for folder, some in by_folder.items():
        folder.mkdir(parents=True, exist_ok=True)
        for k in range(0, len(some), 200):
            do(*container.COPY, *some[k : k + 200], str(folder))
    if boxed:  # in the container the copy has the path of the bot's folder, so no path has to change
        if kept.exists():
            do(*container.COPY, str(kept), str(container.own(to)))
        return to
    for name, target in links:
        (to / name).unlink()
        os.symlink(to / target, to / name)
    for name in texts:
        f = to / name
        was = f.stat()
        f.chmod(was.st_mode | 0o200)
        f.write_bytes(here.sub(lambda _: os.fsencode(to), f.read_bytes()))
        f.chmod(was.st_mode)
        os.utime(f, ns=(was.st_atime_ns, was.st_mtime_ns))
    return to


class Trial:
    """Runs the proof and the checks in the copy, and puts the copy back after each run."""

    def __init__(self, sw, p, wt):
        self.sw, self.p, self.wt, self.t0, self.took, self.kept = sw, p, wt, time.time(), {}, 0
        self.sha = sw.git(wt, "rev-parse", "HEAD").stdout.strip()
        self.dir = copy(sw, p, wt, self.sha, self.left)
        self.had = others(sw, self.dir)

    def left(self):
        """Seconds, without those that are kept for the good code at the end."""
        return LONGEST - (time.time() - self.t0) - self.kept

    def run(self, cmd):
        """`ok`, `failed`, `slow`, or `over` if the time for all of it is up."""
        left, t = self.left(), time.time()
        most = min(max(WAIT, 3 * self.took[cmd]) if cmd in self.took else self.sw.PROOF_TIMEOUT, self.sw.PROOF_TIMEOUT)
        if left <= 0:
            return "over"
        r = self.sw.steps.probe(self.sw, self.p, cmd, self.dir, min(most, left), self.wt)
        if r.returncode == 124 and time.time() - t >= min(most, left):
            return "slow" if most < left else "over"
        self.took.setdefault(cmd, time.time() - t)
        return "failed" if r.returncode else "ok"

    def all(self):
        """(what the first command says that does not pass, that command)"""
        got = next(((x, c) for c, x in ((c, self.run(c)) for c in list(self.took)) if x != "ok"), ("ok", ""))
        self.back()
        return got

    def back(self):
        cleanup.stop_processes(self.sw, self.dir)  # a server with a fault in it would answer the next run
        # not `reset --hard`: if a command went to a branch, that would move the owner's branch
        r = self.sw.git(self.dir, "-c", "core.hooksPath=/dev/null", "checkout", "-q", "-f", "--detach", self.sha)
        if r.returncode:
            raise RuntimeError("could not put the copy back: " + r.stderr.strip()[-200:])
        for name in others(self.sw, self.dir) - self.had:
            self.sw.sh(["rm", "-rf", "--", str(self.dir / name.rstrip("/"))])

    def tries(self, f, text):
        """The fault is made part of the last commit, because some checks fail for an edit that is not committed, and some for
        a commit that is not worded as they want."""
        (self.dir / f).write_bytes(text.encode())
        who = ["-c", "user.name=swarm", "-c", "user.email=swarm@localhost", "-c", "commit.gpgsign=false"]
        how = ["commit", "-q", "-a", "--amend", "--no-edit", "--allow-empty"]
        r = self.sw.git(self.dir, *who, "-c", "core.hooksPath=/dev/null", *how)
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
            or re.search(r"\.d\.[mc]?ts$", f)  # only types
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
        if (wt / ".gitmodules").exists():
            out["why"] += ". This project has submodules, and they are empty in the copy"
        return
    for c in p.get("checks", []):
        if c != it["proof"] and t.run(c) != "ok":  # it depends on something else
            t.took.pop(c, None)
            out["unused"].append(c)
    t.back()
    t.kept = 5 + 1.5 * sum(t.took.values())
    for f, text, at, _, new, *shown in spread(found, n):
        rows = text.split("\n")
        rows[at - 1 : at] = [] if new is None else [new]
        got, by = t.tries(f, "\n".join(rows))
        if got == "over":
            out["why"] = "the time was up"
            break
        seen.setdefault(f, []).append(got)
        out["tried"] += 1
        out["slow"] += got == "slow"
        kind = "noticed" if by == it["proof"] else "only_check"
        out[kind] += got == "failed"
        if got == "ok" or got == "failed" and kind == "only_check":
            out["missed"].append([f, at, *(x[:120] for x in shown), by])
    for f, results in seen.items():  # is this file used at all?
        if set(results) == {"ok"} and t.tries(f, "((( this is not code\n")[0] == "ok":
            out["unused_files"].append(f)
    t.kept = 0
    out["sure"] = not (out["noticed"] or out["only_check"] or out["slow"]) or t.all()[0] == "ok"


def check(sw, p, it, wt, base, files):
    """(what the checker should know, the numbers). Nothing that goes wrong here may stop work that has passed."""
    n = limit(p)
    files = [f for f in files if any(sw.within(f, a) for a in p.get("risky", []))] if n else []
    if not files:
        return [], {}
    out = {k: 0 for k in COUNTS}
    out.update({k: [] for k in ("missed", "unused", "unused_files", "unread")}, why="", sure=True)
    try:
        attempt(sw, p, it, wt, base, files, n, out)
    except Exception as x:
        out["why"] = f"it broke off: {type(x).__name__}: {x}"[:300]
        out["sure"] = False
    finally:
        try:
            drop(sw, p, wt)
        except Exception as x:  # the clean-up when the item is over tries again
            out["why"] = out["why"] or f"its copy could not be removed: {x}"[:300]
    say = words(out)
    if not out["sure"]:  # so that `swarm score` counts nothing that may not be true
        out.update(dict.fromkeys(COUNTS, 0), why=out["why"] or UNSURE)
    return say, out


COUNTS = ("found", "tried", "noticed", "only_check", "slow")
UNSURE = "the good code did not pass again after the faults, so some may only seem to be noticed or slow"


def words(o):
    say = []
    line = lambda f, at, a, b: f"{f}:{at}: `{a}` " + (f"became `{b}`" if b else "was left out")  # noqa: E731
    missed = [line(*x) for *x, by in o["missed"] if not by]
    by_check = [f"{line(*x)} (`{by[:80]}`)" for *x, by in o["missed"] if by]
    if missed or by_check or o["slow"]:
        ends = {
            "noticed by the proof": o["noticed"],
            "only by a project check": o["only_check"],
            "ran out of time": o["slow"],
            "noticed by nothing": len(missed),
        }
        text = (
            f"small faults in changed lines on risky paths, to test the tests: {o['tried']} tried, "
            + ", ".join(f"{n} {k}" for k, n in ends.items() if n)
            + ".\nCode put them in one at a time, in a copy. A missed fault alone is no reason to fail the change, and some change "
            "nothing that anyone can see. If access, money or data would be at risk with it, fail the change and name the "
            "missing test. The code below is quoted from the change."
        )
        if missed:
            text += "\nNothing noticed these. Look hardest at these lines, and try them yourself at their limits:"
            text += "".join("\n  - " + x for x in missed)
        if by_check:
            text += "\nOnly a project check failed for these, and not the proof. If that check runs no tests, nothing tests them:"
            text += "".join("\n  - " + x for x in by_check)
        say.append(text)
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
    if not o["sure"] and o["tried"]:
        say.append("do not rely on the numbers of the small faults: " + UNSURE)
    if o["why"] or o["unread"]:
        why = [o["why"]] * bool(o["why"]) + ["not read: " + ", ".join(o["unread"][:5])] * bool(o["unread"])
        say.append("small faults, which test the tests, were not all tried. " + ". ".join(why))
    return say
