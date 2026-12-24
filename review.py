"""An optional code review by a bot that is told nothing about how the change was made. Off unless a project asks for it.

It reads the change before the checker runs it. It can only stop a change: a pass takes no other check away."""

import re

BOT = "swarm-reviewer"  # not just "reviewer", because the owner may have a Hermes profile with that name


def wanted(p):
    return bool(p.get("code_review")) or any(r.get("code_review") for r in (p.get("repos") or {}).values())


def ready(sw):
    """The installer adds this bot only when the owner asks: python3 install.py --add-reviewer"""
    return (sw.HERMES / "profiles" / BOT / ".ticket-swarm").exists()


def card(sw, p, project, it, e, wt):
    """Only the request, the rules and the change. Test results, notes from other bots, what code noticed and earlier verdicts
    are left out, because each of them hints at what to think."""
    src = sw.home(project) / "intake" / f"{e.get('from', '')}.md"
    asked = e.get("from") and src.exists()
    return (
        f"Goal: {it['goal']}\n"
        + (f"\nThe original request is in {src}. This change may be one part of it.\n" if asked else "")
        + f"\nProject rules: {p['rules']}\n\nThe code is in {wt}. Read the change with:\n\n"
        f"git diff origin/{p.get('main', 'main')}...{e['sha']}\n\n"
        "Do not change any file. Finish with kanban_complete and a summary that starts `VERDICT: PASS` or `VERDICT: FAIL`.\n"
    )


def verdict(text):
    """PASS, FAIL or nothing, for the reviewer and the checker. Both are told to start with it, so a verdict at the start counts,
    whatever is quoted further on. If there is none at the start, one FAIL anywhere outweighs every PASS."""
    first = re.match(r"\W*VERDICT:\s*(PASS|FAIL)", text or "")
    said = [first[1]] if first else re.findall(r"VERDICT:\s*(PASS|FAIL)", text or "")
    return "FAIL" if "FAIL" in said else "PASS" if said else ""
