"""An optional code review by a bot that is told nothing about how the change was made. Off unless a project asks for it.

It reads the change before the checker runs it. It can only stop a change: a pass takes no other check away."""

import re

BOT = "swarm-reviewer"  # not just "reviewer", because the owner may have a Hermes profile with that name


def wanted(p):
    return bool(p.get("code_review")) or any(r.get("code_review") for r in (p.get("repos") or {}).values())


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
