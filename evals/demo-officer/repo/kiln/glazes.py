"""Fetches a glaze recipe as text from the two sites that studios use."""

import urllib.error
import urllib.request
from urllib.parse import urlsplit

from .auth import Refused

HOSTS = ("glazes.example", "recipes.potters.example")
LONGEST = 100_000


class Stay(urllib.request.HTTPRedirectHandler):
    """A redirect could lead to another host, so none is followed."""

    def redirect_request(self, *a):
        return None


def get(url):
    with urllib.request.build_opener(Stay).open(url, timeout=5) as r:
        return r.read(LONGEST)


def fetch(url, get=get):
    try:
        parts = urlsplit(url)
        good = parts.scheme == "https" and parts.netloc in HOSTS
    except ValueError:
        good = False
    if not good:
        raise Refused("Recipes come from " + " or ".join(HOSTS) + ".")
    try:
        return get(url).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError, ValueError):
        raise Refused("That recipe could not be read.") from None
