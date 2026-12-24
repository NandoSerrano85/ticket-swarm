"""The command line. See README.md."""

import argparse
import sys
from datetime import date

from . import loans, report, store
from .fees import dollars


def parser():
    p = argparse.ArgumentParser(prog="toolshed")
    p.add_argument("--file", default="shed.json")
    p.add_argument("--today", type=date.fromisoformat, default=date.today())
    do = p.add_subparsers(dest="do", required=True)
    for name, words in (
        ("add", ["tool", "price"]),
        ("lend", ["tool", "member"]),
        ("back", ["tool"]),
        ("mine", ["member"]),
        ("list", []),
        ("late", []),
        ("report", []),
    ):
        c = do.add_parser(name)
        for w in words:
            c.add_argument(w, type=int if w == "price" else str)
    return p


def loan_lines(found):
    return [f"{x['tool']}: {x['member']}, due {x['due']}" for x in found] or ["Nothing on loan."]


def run(shed, a):
    """Does one command and returns the lines to print."""
    if a.do == "add":
        loans.add(shed, a.tool, a.price)
        return [f"Added {a.tool}."]
    if a.do == "lend":
        return [f"Due {loans.lend(shed, a.tool, a.member, a.today)['due']}."]
    if a.do == "back":
        fee = loans.give_back(shed, a.tool, a.today)
        return [f"Late fee: {dollars(fee)}" if fee else "Thank you."]
    if a.do == "mine":
        return loan_lines(loans.of(shed, a.member))
    if a.do == "late":
        return loan_lines(loans.late(shed, a.today))
    if a.do == "list":
        return report.listing(shed)
    return report.summary(shed, a.today)


def main(argv=None):
    a = parser().parse_args(argv)
    shed = store.load(a.file)
    try:
        lines = run(shed, a)
    except loans.Refused as x:
        print(x, file=sys.stderr)
        return 1
    if a.do in ("add", "lend", "back"):
        store.save(a.file, shed)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
