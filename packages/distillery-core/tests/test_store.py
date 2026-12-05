from datetime import timedelta
from io import BytesIO

import pytest

from distillery.core.api import ArtifactStore
from distillery.core.testing import InMemoryStore, ManualClock
from distillery.core.testing.contracts import ArtifactStoreContract


class TestInMemoryStore(ArtifactStoreContract):
    @pytest.fixture
    def store(self) -> ArtifactStore:
        return InMemoryStore()


def test_last_modified_comes_from_the_store_clock() -> None:
    clock = ManualClock()
    store = InMemoryStore(clock)
    store.put("a", BytesIO(b"x"))
    clock.advance(timedelta(minutes=3))
    store.put("b", BytesIO(b"x"))
    assert store.head("b").last_modified - store.head("a").last_modified == timedelta(minutes=3)
