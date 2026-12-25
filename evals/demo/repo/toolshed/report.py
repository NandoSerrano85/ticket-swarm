"""What people read: the list of tools and the summary."""

from .fees import dollars


def names(shed):
    return sorted(shed["tools"], key=lambda x: (x.lower(), x))


def listing(shed):
    out = {x["tool"] for x in shed["loans"]}
    return [f"{x} (out)" if x in out else x for x in names(shed)]


def summary(shed, today):
    late = [x for x in shed["loans"] if x["due"] <= today.isoformat()]
    return [
        f"Tools: {len(shed['tools'])}",
        f"On loan: {len(shed['loans'])}",
        f"Late: {len(late)}",
        f"Owed: {dollars(sum(shed['owed'].values()))}",
    ]
