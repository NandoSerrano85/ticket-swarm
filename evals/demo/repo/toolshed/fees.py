"""What a late tool costs, in whole cents."""

PER_DAY = 50


def late(due, today):
    return max(0, (today - due).days) * PER_DAY


def dollars(cents):
    return f"${cents // 100}.{cents % 100:02}"
