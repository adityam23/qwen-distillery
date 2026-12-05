"""The base of the plugins' in-process stand-ins for their HTTP services."""

import json
from abc import ABC, abstractmethod
from typing import Any, ClassVar

import httpx


class FakeService(ABC):
    """An HTTP service answered in process by ``answer``.

    Set ``failure`` to answer every request with that HTTP status, in the body ``failed``
    gives, or ``unreachable`` to fail every request before it gets a reply.
    """

    url: ClassVar[str]

    def __init__(self) -> None:
        self.failure: int | None = None
        self.unreachable = False

    def client(self) -> httpx.Client:
        """A client whose requests this service answers."""
        return httpx.Client(base_url=self.url, transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.unreachable:
            raise httpx.ConnectError("unreachable", request=request)
        if self.failure is not None:
            return self.failed(self.failure)
        return self.answer(request)

    @abstractmethod
    def answer(self, request: httpx.Request) -> httpx.Response:
        """The reply to ``request``."""

    def failed(self, status: int) -> httpx.Response:
        """The reply to every request while ``failure`` is set."""
        return httpx.Response(status)


def json_body(request: httpx.Request) -> dict[str, Any]:
    """The JSON object ``request`` sent."""
    return json.loads(request.content)
