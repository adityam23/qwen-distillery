"""Fetching from the sites problems come from, politely: one request at a time, under a generic
user agent, and only where the site's ``robots.txt`` allows it (ADR-0042, ADR-0049)."""

from typing import Final
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx

USER_AGENT: Final = "qwen-distillery"
_TIMEOUT: Final = httpx.Timeout(30.0, read=300.0)


class SourceError(RuntimeError):
    """A source could not be fetched; the message says why. A source whose files do not hold
    what they should raises ``FormatError``."""


def http_client() -> httpx.Client:
    """The client sources are fetched with."""
    return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=_TIMEOUT, follow_redirects=True)


class Robots:
    """What a site's ``robots.txt`` lets ``USER_AGENT`` fetch, read once. A site without one
    allows everything."""

    def __init__(self, url: str, client: httpx.Client) -> None:
        """Reads the ``robots.txt`` of the site ``url`` is on."""
        self._url = urljoin(url, "/robots.txt")
        try:
            response = client.get(self._url)
        except httpx.HTTPError as error:
            raise SourceError(f"cannot read {self._url}: {error}") from None
        self._rules = RobotFileParser()
        self._rules.parse([] if response.status_code >= 400 else response.text.splitlines())

    def check(self, url: str) -> None:
        """Raises ``SourceError`` unless ``url`` may be fetched."""
        if not self._rules.can_fetch(USER_AGENT, url):
            raise SourceError(f"{self._url} does not allow fetching {url}")
