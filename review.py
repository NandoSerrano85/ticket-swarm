"""An optional code review by a bot that is told nothing about how the change was made. Off unless a project asks for it.

With `code_review` it reads the change before the checker runs it. With `pr_review` it reads the open pull request in
depth, and what it finds is written there and fixed there. It can only stop a change: a pass takes no other check away."""

import re

import security

BOT = "swarm-reviewer"  # not just "reviewer", because the owner may have a Hermes profile with that name
MARK = "<!-- ticket-swarm: code review -->"  # on the swarm's own comment, so it is never taken for a person's request
# With `"pr_review": 2`, an answered review is followed by "due" again until there were two. `read_rounds` counts them.
# A pull request's review is due, then passed, or fix (found something), fixing (a builder has it) and fixed. It is failed
# when the reviewer could not read it, and left when a person has to decide: no round of fixes was left, a fix failed,
# someone pushed to it, or the worktree is not what was pushed.
WAITS = ("due", "fix", "fixing", "failed", "left")  # in these, code must not merge it
MOST = 3  # reviews of one pull request, as many as there are rounds of fixes
LIMIT = 20_000  # characters of what a review found. GitHub takes 65,536 in a comment


def wanted(p):
    return any(q.get(k) for q in (p, *(p.get("repos") or {}).values()) for k in ("code_review", "pr_review"))


def rounds(p):
    """How many reviews an open pull request gets, each by a new bot. `true` is one. An odd value is on, so it is one too."""
    if not p.get("pr_review"):
        return 0
    try:
        return min(max(int(p["pr_review"]), 1), MOST)
    except (TypeError, ValueError, OverflowError):
        return 1


def ready(sw):
    """The installer adds this bot only when the owner asks: python3 install.py --add-reviewer"""
    return (sw.HERMES / "profiles" / BOT / ".ticket-swarm").exists()


def request(sw, project, e):
    """The file with what was asked, or None. After a new plan that is the request behind the item that failed. The planner's
    own request then holds what the bots said about the earlier work, which nobody who judges the new work should read."""
    k = e.get("asked") or e.get("from") or ""
    src = sw.home(project) / "intake" / f"{k}.md"
    return src if k and not k.startswith("retry-") and src.exists() else None


def card(sw, p, project, it, e, wt):
    """Only the request, the rules and the change. Test results, notes from other bots, what code noticed and earlier verdicts
    are left out, because each of them hints at what to think."""
    src = request(sw, project, e)
    return (
        f"Goal: {it['goal']}\n"
        + (f"\nThe original request is in {src}. This change may be one part of it.\n" if src else "")
        + f"\nProject rules: {p['rules']}\n\nThe code is in {wt}. Read the change with:\n\n"
        f"git diff origin/{p.get('main', 'main')}...{e['sha']}\n\n"
        "Do not change any file. Finish with kanban_complete and a summary that starts `VERDICT: PASS` or `VERDICT: FAIL`.\n"
    )


def deep(sw, p, project, it, e, wt):
    """The card for an open pull request. It has what `card` has and nothing more: what was written on the pull request
    would tell the reviewer what to think."""
    src = request(sw, project, e)
    return (
        f"Goal: {it['goal']}\n"
        + (f"\nThe original request is in {src}. This change may be one part of it.\n" if src else "")
        + f"\nProject rules: {p['rules']}\n\nA pull request is open for this change. Review it in depth before it is merged. "
        "Be very critical, dig deep and name every issue you find.\n\n"
        f"The code is in {wt}. Read the whole change with:\n\ngit diff origin/{p.get('main', 'main')}...{e['head']}\n\n"
        "Then read the code around it: who calls what changed, what it calls, and its tests. Look for wrong results, lost or "
        "changed data, errors that are hidden, missing access checks, callers that now break, and tests that would still pass "
        "with the logic wrong. For each finding give the file and line, the input or state that breaks it, what happens, and "
        "the smallest fix. Put the most serious first, and mark the small ones `small`. Check each finding against the code "
        "before you write it down, and invent none to fill the list. Leave out style and taste.\n\n"
        "What you find is written on the pull request, and a builder fixes it there. Do not change any file. Finish with "
        "kanban_complete and a summary that starts `VERDICT: FAIL` if something must be fixed, or else `VERDICT: PASS`. After "
        "either, list what you found, also the small things.\n"
    )


def short(text):
    """What a review found, without its verdict or a secret. The pull request, the builder and the checker all get this."""
    text = security.redact(re.sub(r"\A\W*" + SAID + r"[*_ \t.:-]*\n?", "", text or "")).strip()
    if len(text) > LIMIT:
        text = text[:LIMIT].rsplit("\n", 1)[0] + "\n\nThe rest of the list is left out, because it is too long."
    return text


def answer(text):
    """For the checker of a round of fixes. Else nobody would look whether the fix answers the review."""
    return (
        "\nThis change answers a review of the open pull request. Look at each point below. Fail the change if a point is "
        "neither fixed nor shown to be wrong. A point marked `small` is no reason to fail it.\n\n" + short(text) + "\n"
    )


def comment(text, found, fixed=True, nth=""):
    """What goes on the pull request. A bot's text goes in a code block, where GitHub acts on no mention or keyword.
    It starts with /swarm only when a builder will act on it."""
    text = short(text).replace("```", "~~~")
    head = f"The code reviewer read this pull request with fresh eyes{nth} and found "
    if found and fixed:
        head = "/swarm\n" + head + "the following. A builder fixes it here."
    elif found:
        head += "the following. No round of fixes is left, so it is left to a person."
    else:
        head += "nothing that must be fixed."
    return head + (f"\n\n```text\n{text}\n```" if text else "") + f"\n\n{MARK}\n"


SAID = r"(?i:VERDICT)(?:\W*:\W*(PASS)|\W*((?i:FAIL)))"  # bots add bold and small letters. A fail is read more widely than a pass


def starts(text):
    """Whether it starts with a verdict."""
    return bool(re.match(r"\W*" + SAID, text or ""))


def verdict(text):
    """PASS, FAIL or nothing, for the reviewer and the checker. Both are told to start with it, so a verdict at the start counts,
    whatever is quoted further on. If there is none at the start, one FAIL anywhere outweighs every PASS."""
    first = re.match(r"\W*" + SAID, text or "")
    said = [first] if first else list(re.finditer(SAID, text or ""))
    return "FAIL" if any(m[2] for m in said) else "PASS" if said else ""
