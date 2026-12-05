"""NtfyNotifier against a live ntfy server: ``DISTILLERY_NTFY_TEST_URL``, or a container."""

import uuid
from collections.abc import Callable, Iterator

import httpx
import pytest

from distillery.core.api import Notifier
from distillery.core.testing.contracts import NotifierContract
from distillery.core.testing.services import Container, live_service
from distillery.notifiers.ntfy import NtfyNotifier, NtfySettings
from distillery.notifiers.ntfy.testing import published

pytestmark = pytest.mark.integration

NTFY = Container("docker.io/binwiederhier/ntfy:v2.38.3", 80, command=("serve",))


def _healthy(url: str) -> None:
    httpx.get(f"{url}/v1/health").raise_for_status()


@pytest.fixture(scope="module")
def ntfy_url() -> Iterator[str]:
    with live_service("DISTILLERY_NTFY_TEST_URL", NTFY, _healthy) as url:
        yield url


class TestNtfyLive(NotifierContract):
    @pytest.fixture
    def settings(self, ntfy_url: str) -> NtfySettings:
        return NtfySettings(url=ntfy_url, topic=f"contract-{uuid.uuid4().hex}")

    @pytest.fixture
    def notifier(self, settings: NtfySettings) -> Notifier:
        return NtfyNotifier(settings)

    @pytest.fixture
    def delivered(self, settings: NtfySettings) -> Callable[[], int]:
        client = httpx.Client(base_url=settings.url)
        return lambda: len(published(client, settings.topic))

    @pytest.fixture
    def unreachable(self, settings: NtfySettings) -> Notifier:
        return NtfyNotifier(settings.model_copy(update={"url": "http://127.0.0.1:9"}))
