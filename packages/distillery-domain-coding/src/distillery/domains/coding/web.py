"""Fetching from the sites problems come from, politely: one request at a time, under a generic
user agent, and only where the site's ``robots.txt`` allows it (ADR-0042, ADR-0049). Requests go
through the node's tailnet proxy, where there is one (ADR-0065)."""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError
from pydantic.alias_generators import to_camel

from distillery.domains.coding.files import FormatError
from distillery.http import connect

USER_AGENT: Final = "qwen-distillery"
REQUEST_SECONDS: Final = 2.0
"""The pause before each request a ``Site`` makes."""


class SourceError(RuntimeError):
    """A source could not be fetched; the message says why, and ``status`` is the HTTP status
    the site replied with, if it replied. A source whose files do not hold what they should
    raises ``FormatError``."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def http_client() -> httpx.Client:
    """The client sources are fetched with, through the node's tailnet proxy if it has one."""
    return connect(
        "",
        timeout_seconds=30.0,
        read_timeout_seconds=300.0,
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    )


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


class Site:
    """A site whose pages are fetched ``REQUEST_SECONDS`` apart, where its ``robots.txt``
    allows."""

    def __init__(self, url: str, client: httpx.Client, sleep: Callable[[float], None]) -> None:
        """Reads the ``robots.txt`` of the site ``url`` is on."""
        self._client = client
        self._sleep = sleep
        self._robots = Robots(url, client)

    def get(self, url: str, params: Mapping[str, str] | None = None) -> httpx.Response:
        """The reply to a GET of ``url``. Raises ``SourceError`` when it fails."""
        self._robots.check(url)
        self._sleep(REQUEST_SECONDS)
        try:
            response = self._client.get(url, params=params)
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            raise SourceError(f"cannot fetch {url}: {error}", error.response.status_code) from None
        except httpx.HTTPError as error:
            raise SourceError(f"cannot fetch {url}: {error}") from None
        return response

    def download(self, url: str, path: Path) -> None:
        """Writes the file at ``url`` to ``path`` as it arrives. Raises ``SourceError`` when
        the download fails."""
        self._robots.check(url)
        self._sleep(REQUEST_SECONDS)
        try:
            with self._client.stream("GET", url) as response:
                response.raise_for_status()
                with path.open("wb") as file:
                    for chunk in response.iter_bytes():
                        file.write(chunk)
        except httpx.HTTPError as error:
            raise SourceError(f"cannot download {url}: {error}") from None

    def read[T](self, url: str, shape: type[T], params: Mapping[str, str] | None = None) -> T:
        """The JSON at ``url`` as ``shape``. Raises ``SourceError`` when the fetch fails, and
        ``FormatError`` when the reply does not have that shape."""
        return decoded(self.get(url, params), shape)


def decoded[T](response: httpx.Response, shape: type[T]) -> T:
    """The JSON ``response`` holds, as ``shape``. Raises ``FormatError`` when it holds no JSON
    or not that shape."""
    url = str(response.request.url.copy_with(query=None))
    try:
        content = json.loads(response.content)
    except ValueError:
        raise FormatError(f"{url} does not reply JSON") from None
    return validated(content, shape, url)


class CamelModel(BaseModel):
    """JSON a site replies, whose keys are the fields' names in camel case."""

    model_config = ConfigDict(frozen=True, alias_generator=to_camel)


def validated[T](value: object, shape: type[T], what: str) -> T:
    """``value``, decoded from JSON, as ``shape``. Raises ``FormatError``, naming ``what`` the
    value is, when it does not have that shape."""
    try:
        return TypeAdapter(shape).validate_python(value)
    except ValidationError as error:
        raise FormatError(f"{what} does not hold what it should: {error}") from None


@dataclass(frozen=True)
class Fetching:
    """What a source collects its problems with."""

    directory: Path
    """An empty directory of the source's own, for the files it downloads."""
    client: httpx.Client
    sleep: Callable[[float], None]
    """How a ``Site`` pauses between requests."""
    released_after: date
    """Problems of contests that started on or before this day are excluded."""

    def site(self, url: str) -> Site:
        """The site ``url`` is on."""
        return Site(url, self.client, self.sleep)
