"""Security checks that run in code on every change. A bot cannot skip or edit them.

STOP findings reject the change. LOOK findings send it to the checker with a note, whatever its size.
Findings name the file and the rule, never the secret itself.
"""

import math
import re

SECRETS = {
    "private key": r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----",
    "AWS key": r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b",
    "GitHub token": r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})\b",
    "Anthropic or OpenAI key": r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{32,}",
    "Stripe live key": r"\b[sr]k_live_[A-Za-z0-9]{16,}\b",
    "Shopify token": r"\bshp(?:at|ca|pa|ss)_[a-fA-F0-9]{32}\b",
    "Slack token": r"\bxox[abprs]-[A-Za-z0-9-]{20,}",
    "Google key": r"\bAIza[0-9A-Za-z_-]{35}\b",
    "Discord token": r"\b[MNO][A-Za-z0-9_-]{23,27}\.[A-Za-z0-9_-]{6}\.[A-Za-z0-9_-]{27,}",
    "password in a URL": r"\b[a-z][a-z0-9+]*://[^\s:/@]+:(?!password|postgres|test|dev|example|\$|<|\{)[^\s:/@]{8,}@(?!localhost|127\.0\.0\.1)",
}
NAMED = re.compile(
    r"""(?i)(?:secret|token|passw(?:or)?d|api_?key|private_?key)["']?\s*[:=]\s*["']([A-Za-z0-9+/_=-]{20,})["']"""
)
SECRET_FILES = re.compile(
    r"(^|/)(\.env(?!\.example$|\.sample$|\.template$)[^/]*|id_(rsa|ed25519|ecdsa)|[^/]+\.(pem|p12|pfx|keystore))$"
)
STOP = {
    "certificate checks turned off": r"rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED|InsecureSkipVerify\s*:\s*true|verify\s*=\s*False",
    "a security scanner silenced": r"gitleaks:allow|nosemgrep|#\s*nosec\b|//\s*#nosec|eslint-disable[^\n]*security",
    "a push check skipped": r"--no-verify\b",
}
LOOK = {
    "runs shell commands or dynamic code": r"\bchild_process\b|\bexecSync\(|\beval\(|new Function\(|exec\.Command\(|os\.system\(|shell\s*=\s*True",
    "puts raw HTML on a page": r"dangerouslySetInnerHTML|\.innerHTML\s*=|v-html",
    "builds SQL by hand": r"sql\.raw\(|\$queryRawUnsafe|\$executeRawUnsafe|(?i:query|exec)\w*\(\s*(?:`[^`]*\$\{|fmt\.Sprintf|f[\"'])",
    "touches login, sessions or permissions": r"(?i)\b(?:session|jwt|oauth|csrf|cookie|bcrypt|argon2|authoriz|permission|tenant_?id)\w*",
    "opens access to other sites": r"(?i)Access-Control-Allow-Origin|cors\(",
    "uses weak randomness or hashing": r"Math\.random\(|\bmd5\b|\bsha1\b",
}
DEPS = re.compile(
    r"(^|/)(package\.json|pnpm-lock\.yaml|package-lock\.json|yarn\.lock|go\.(mod|sum)|requirements[^/]*\.txt|pyproject\.toml|uv\.lock)$"
)
INFRA = re.compile(
    r"(^|/)(Dockerfile[^/]*|docker-compose[^/]*|\.github/|\.railway/|\.npmrc$|Makefile$)|(^|/)migrations?/"
)
PROSE = re.compile(r"\.(md|mdx|txt)$|(^|/)(pnpm-lock\.yaml|package-lock\.json|yarn\.lock|go\.sum)$")
TEST = re.compile(
    r"(^|/)(tests?|__tests__|specs?|e2e|testdata|__snapshots__)/|[._-](test|spec)\.[^/]+$|(^|/)(test_[^/]+|conftest)\.py$|Tests?\.(java|kt|cs|swift)$",
    re.I,
)
SKIPPED = re.compile(
    r"\b(?:it|test|describe|context)\.(?:skip|only|todo|fixme)\b|\bx(?:it|describe|test)\(|pytest\.mark\.(?:skip|xfail)|@(?:unittest\.)?(?:skip|expectedFailure)|@(?:Disabled|Ignore)\b|\bt\.Skip|#\[ignore"
)
ASSERTS = re.compile(r"\bassert|\bexpect\(|\.should\b|\brequire\.[A-Z]|\bt\.(?:Error|Fatal)")
FAKE = re.compile(r"(?i)example|dummy|fake|not-?real|placeholder|changeme|test|xxxx|1234567")


def _random(s):
    """Real secrets look random; ordinary words and ids do not."""
    n = len(s)
    return -sum(c / n * math.log2(c / n) for c in (s.count(x) for x in set(s))) > 3.8 and re.search(r"\d", s)


def secret_in(line):
    for name, rx in SECRETS.items():
        if re.search(rx, line):
            return name
    m = NAMED.search(line)
    return "hard-coded secret" if m and _random(m[1]) and not FAKE.search(m[1]) else None


def redact(text):
    for rx in SECRETS.values():
        text = re.sub(rx, "[hidden]", text)
    return NAMED.sub(lambda m: m[0].replace(m[1], "[hidden]"), text)


def added(patch):
    """(file, added line) pairs from `git diff` or `git log -p` output."""
    name, head = "", True
    for ln in patch.splitlines():
        if ln.startswith("diff --git "):
            head, name = True, ""
        elif head and ln.startswith("+++ "):
            name = ln[6:] if ln[4:].startswith("b/") else ""
        elif ln.startswith("@@"):
            head = False
        elif not head and name and ln.startswith("+"):
            yield name, ln[1:]


def weakened(diff):
    """Signs that a test was made easier to pass: a new skip, or an existing test file that checks less than before."""
    out, name, head, old, net = [], "", True, False, {}
    for ln in diff.splitlines():
        if ln.startswith("diff --git "):
            head, name, old = True, "", False
        elif head and ln.startswith("--- "):
            old = ln[4:] != "/dev/null"
        elif head and ln.startswith("+++ "):
            name = ln[6:] if ln[4:].startswith("b/") else ""
        elif ln.startswith("@@"):
            head = False
        elif not head and name and TEST.search(name) and ln[:1] in "+-":
            if ln[0] == "+" and SKIPPED.search(ln):
                out.append(f"a test is skipped or narrowed: {name}")
            if old and ASSERTS.search(ln):
                net[name] = net.get(name, 0) + (1 if ln[0] == "+" else -1)
    out += [f"an existing test checks less than before ({-n} fewer assertions): {f}" for f, n in net.items() if n < 0]
    return list(dict.fromkeys(out))


def scan(history, diff, files):
    """history = every commit on the branch, because a secret that was added then removed still gets pushed."""
    stop, look = [], []
    for f, ln in added(history):
        s = secret_in(ln)
        if s:
            stop.append(f"{s} in {f}. Remove it from every commit on this branch, not just the latest")
    stop += [f"secret file committed: {f}" for f in files if SECRET_FILES.search(f)]
    for f, ln in added(diff):
        if PROSE.search(f):
            continue
        stop += [f"{why} in {f}" for why, rx in STOP.items() if re.search(rx, ln)]
        look += [f"{why}: {f}" for why, rx in LOOK.items() if re.search(rx, ln)]
    look += weakened(diff)
    look += [f"changes dependencies: {f}" for f in files if DEPS.search(f)]
    look += [f"changes build, deploy or database setup: {f}" for f in files if INFRA.search(f)]
    return list(dict.fromkeys(stop)), list(dict.fromkeys(look))
