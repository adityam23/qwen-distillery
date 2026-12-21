"""HTTP clients for the plugins whose services speak HTTP (ADR-0003, ADR-0030).

``connect`` builds a plugin's client; on a mesh node its requests go through the tailnet proxy.
``Service`` sends the requests and raises the plugin's own error for an error reply, an
unexpected reply or a request that got no reply, so no ``httpx`` error escapes a plugin.
Successful replies are parsed into ``Reply`` models.
"""

from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from typing import Any, Final

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from distillery.core.api import mesh_proxy

_SHOWN: Final = 300
"""How much of an error reply's body a message quotes when the reply names no detail."""


class Reply(BaseModel):
    """The part of a service's JSON reply a plugin reads. Fields it does not read are ignored, so
    a service that adds fields breaks nothing."""

    model_config = ConfigDict(frozen=True, extra="ignore")


def connect(
    base_url: str,
    *,
    timeout_seconds: float,
    headers: Mapping[str, str] | None = None,
    read_timeout_seconds: float | None = None,
    follow_redirects: bool = False,
) -> httpx.Client:
    """A client for the service at ``base_url``, or for any site when it is empty, through the
    mesh proxy on a mesh node. Reads wait ``read_timeout_seconds`` when it is set, and
    ``timeout_seconds`` otherwise."""
    read = timeout_seconds if read_timeout_seconds is None else read_timeout_seconds
    return httpx.Client(
        base_url=base_url,
        headers=headers,
        proxy=mesh_proxy(),
        timeout=httpx.Timeout(timeout_seconds, read=read),
        follow_redirects=follow_redirects,
    )


class Service:
    """Requests to one HTTP service, whose failures raise ``error``.

    ``error`` is called with a message naming the request and what went wrong. ``detail`` is
    the field of an error reply's JSON body that says what went wrong. Override ``failed`` for
    an error that carries more of the reply.
    """

    def __init__(
        self, client: httpx.Client, error: Callable[[str], Exception], *, detail: str = "detail"
    ) -> None:
        self._client = client
        self._error = error
        self._detail = detail

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """The reply to the request, whatever its status. Raises ``error`` if none came."""
        try:
            return self._client.request(method, path, **kwargs)
        except httpx.HTTPError as failure:
            raise self._error(f"{method} {path}: {failure or type(failure).__name__}") from None

    @contextmanager
    def stream(self, method: str, path: str, **kwargs: Any) -> Generator[httpx.Response]:
        """The successful reply to the request, open while its body arrives. Raises the error
        ``failed`` gives for an error reply, and ``error`` if no reply came or its body stopped
        arriving."""
        try:
            with self._client.stream(method, path, **kwargs) as response:
                if response.is_error:
                    response.read()
                    raise self.failed(response)
                yield response
        except httpx.HTTPError as failure:
            raise self._error(f"{method} {path}: {failure or type(failure).__name__}") from None

    def call(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """The successful reply to the request. Raises ``error`` for any other outcome."""
        return self.check(self.request(method, path, **kwargs))

    def check(self, response: httpx.Response) -> httpx.Response:
        """``response`` if it succeeded. Raises the error ``failed`` gives otherwise."""
        if response.is_error:
            raise self.failed(response)
        return response

    def parse[M: BaseModel](self, response: httpx.Response, model: type[M]) -> M:
        """The successful reply ``response`` as ``model``."""
        self.check(response)
        try:
            return model.model_validate_json(response.content)
        except ValidationError as error:
            raise self._error(f"{_request(response)}: unexpected reply: {error}") from None

    def failed(self, response: httpx.Response) -> Exception:
        """The error for the error reply ``response``."""
        return self._error(self.describe(response))

    def describe(self, response: httpx.Response) -> str:
        """The request, the status and the detail of the error reply ``response``."""
        return f"{_request(response)}: {response.status_code} {self.detail(response)}"

    def detail(self, response: httpx.Response) -> str:
        """What the error reply ``response`` says went wrong, or the start of its body."""
        return field(response, self._detail) or response.text[:_SHOWN]


def field(response: httpx.Response, name: str) -> str:
    """The text field ``name`` of the JSON object ``response`` holds, or ``""``."""
    try:
        body: object = response.json()
    except ValueError:
        return ""
    value = body.get(name) if isinstance(body, dict) else None  # pyright: ignore[reportUnknownMemberType, reportUnknownVariableType]
    return value if isinstance(value, str) else ""


def _request(response: httpx.Response) -> str:
    return f"{response.request.method} {response.request.url.path}"
