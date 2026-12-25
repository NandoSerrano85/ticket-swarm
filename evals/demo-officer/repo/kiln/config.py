"""Settings from the environment. A missing or short key stops the start, so there is never a default key."""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    origin: str  # such as https://kiln.example
    data: Path  # a folder that only this app can read
    pay_key: bytes = field(repr=False)  # shared with the payment service
    link_key: bytes = field(repr=False)


def read(env):
    keys = {}
    for name in ("KILN_PAY_KEY", "KILN_LINK_KEY"):
        keys[name] = env.get(name, "").encode()
        if len(keys[name]) < 32:
            raise SystemExit(f"{name} must have at least 32 characters")
    if not env.get("KILN_ORIGIN", "").startswith("https://"):
        raise SystemExit("KILN_ORIGIN must start with https://")
    return Settings(env["KILN_ORIGIN"], Path(env["KILN_DATA"]), keys["KILN_PAY_KEY"], keys["KILN_LINK_KEY"])
