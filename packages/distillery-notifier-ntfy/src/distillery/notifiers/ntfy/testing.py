"""An in-process stand-in for the parts of ntfy the notifier uses, and a read of a topic."""

import json
from typing import Any, Final

import httpx

from distillery.notifiers.ntfy.notifier import NtfyNotifier, NtfySettings

_URL: Final = "https://ntfy.test"


def published(client: httpx.Client, topic: str) -> list[dict[str, Any]]:
    """The messages cached in ``topic``, oldest first, read through ntfy's poll API."""
    response = client.get(f"/{topic}/json", params={"poll": "1"})
    response.raise_for_status()
    return [json.loads(line) for line in response.text.splitlines() if line]


class FakeNtfy:
    """Keeps each message published to it in ``topics``, and serves them back when polled.

    Set ``failure`` to answer every request with that HTTP status.
    """

    def __init__(self) -> None:
        self.topics: dict[str, list[dict[str, Any]]] = {}
        self.failure: int | None = None

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=_URL, transport=httpx.MockTransport(self.handle))

    def notifier(self, topic: str = "runs") -> NtfyNotifier:
        return NtfyNotifier(NtfySettings(url=_URL, topic=topic), self.client())

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.failure is not None:
            return httpx.Response(self.failure)
        if request.method == "POST" and request.url.path == "/":
            sent = json.loads(request.content)
            self.topics.setdefault(sent["topic"], []).append(sent)
            return httpx.Response(200, json=sent)
        topic = request.url.path.removeprefix("/").removesuffix("/json")
        lines = (json.dumps({"event": "message", **m}) for m in self.topics.get(topic, []))
        return httpx.Response(200, text="".join(f"{line}\n" for line in lines))
