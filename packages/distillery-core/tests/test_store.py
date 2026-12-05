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


def test_if_match_and_if_none_match_are_exclusive() -> None:
    store = InMemoryStore()
    etag = store.put("a", BytesIO(b"x"))
    with pytest.raises(ValueError, match="mutually exclusive"):
        store.put("a", BytesIO(b"y"), if_match=etag, if_none_match=True)
