"""Who has what, and until when."""

from datetime import date, timedelta

from . import fees

DAYS = 14


class Refused(Exception):
    """The shed says no. The text is for the member."""


def add(shed, tool, price):
    shed["tools"][tool] = {"price": price}


def find(shed, tool):
    if tool not in shed["tools"]:
        raise Refused(f"There is no tool called {tool}.")
    return next((x for x in shed["loans"] if x["tool"] == tool), None)


def lend(shed, tool, member, today):
    if find(shed, tool):
        raise Refused(f"{tool} is out.")
    loan = {"tool": tool, "member": member, "due": (today + timedelta(DAYS)).isoformat()}
    shed["loans"].append(loan)
    return loan


def give_back(shed, tool, today):
    """Ends the loan and returns the late fee in cents."""
    loan = find(shed, tool)
    if not loan:
        raise Refused(f"{tool} is not on loan.")
    fee = fees.late(date.fromisoformat(loan["due"]), today)
    shed["loans"].remove(loan)
    if fee:
        shed["owed"][loan["member"]] = shed["owed"].get(loan["member"], 0) + fee
    return fee


def of(shed, member):
    return [x for x in shed["loans"] if x["member"].lower().startswith(member.lower())]


def late(shed, today):
    return [x for x in shed["loans"] if date.fromisoformat(x["due"]) <= today]
