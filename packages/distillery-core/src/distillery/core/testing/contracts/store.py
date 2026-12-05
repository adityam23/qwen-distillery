"""Conformance suite for ``ArtifactStore`` (ADR-0026).

Subclass ``ArtifactStoreContract`` and provide a ``store`` fixture that yields an empty store,
or a store under a prefix nothing else writes to, given by the ``prefix`` fixture.
"""

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC
from io import BytesIO

import pytest

from distillery.core.api.store import (
    ArtifactStore,
    ETag,
    NotModifiedError,
    ObjectNotFoundError,
    PreconditionFailedError,
)

RACERS = 16
ROUNDS = 5


def _read(store: ArtifactStore, key: str) -> bytes:
    body, _ = store.get(key)
    return body.read()


def _race(attempt: Callable[[int], object]) -> list[int]:
    """Run ``attempt(i)`` for ``RACERS`` threads released at once; return the winners."""
    barrier = threading.Barrier(RACERS)

    def run(i: int) -> int | None:
        barrier.wait()
        try:
            attempt(i)
        except PreconditionFailedError:
            return None
        return i

    with ThreadPoolExecutor(RACERS) as pool:
        return [i for i in pool.map(run, range(RACERS)) if i is not None]


class ArtifactStoreContract:
    """Behaviour every ArtifactStore must show."""

    @pytest.fixture
    def prefix(self) -> str:
        """Key prefix the suite writes under. Override to isolate runs on a shared store."""
        return "contract/"

    def test_put_then_get_returns_content_and_same_etag(
        self, store: ArtifactStore, prefix: str
    ) -> None:
        etag = store.put(f"{prefix}a", BytesIO(b"hello"))
        body, got = store.get(f"{prefix}a")
        assert body.read() == b"hello"
        assert got == etag

    def test_overwrite_changes_etag(self, store: ArtifactStore, prefix: str) -> None:
        first = store.put(f"{prefix}a", BytesIO(b"one"))
        second = store.put(f"{prefix}a", BytesIO(b"two"))
        assert first != second
        assert _read(store, f"{prefix}a") == b"two"

    def test_get_and_head_of_missing_key_raise(self, store: ArtifactStore, prefix: str) -> None:
        with pytest.raises(ObjectNotFoundError):
            store.get(f"{prefix}missing")
        with pytest.raises(ObjectNotFoundError):
            store.head(f"{prefix}missing")

    def test_conditional_get_sends_only_a_changed_object(
        self, store: ArtifactStore, prefix: str
    ) -> None:
        first = store.put(f"{prefix}a", BytesIO(b"one"))
        with pytest.raises(NotModifiedError):
            store.get(f"{prefix}a", if_none_match=first)
        second = store.put(f"{prefix}a", BytesIO(b"two"))
        body, etag = store.get(f"{prefix}a", if_none_match=first)
        assert (body.read(), etag) == (b"two", second)
        with pytest.raises(ObjectNotFoundError):
            store.get(f"{prefix}missing", if_none_match=first)

    @pytest.mark.parametrize("body", [b"12345", b""])
    def test_head_reports_metadata(self, store: ArtifactStore, prefix: str, body: bytes) -> None:
        etag = store.put(f"{prefix}a", BytesIO(body))
        info = store.head(f"{prefix}a")
        assert (info.key, info.etag, info.size) == (f"{prefix}a", etag, len(body))
        assert info.last_modified.utcoffset() == UTC.utcoffset(None)

    def test_if_none_match_creates_only_once(self, store: ArtifactStore, prefix: str) -> None:
        store.put(f"{prefix}a", BytesIO(b"first"), if_none_match=True)
        with pytest.raises(PreconditionFailedError):
            store.put(f"{prefix}a", BytesIO(b"second"), if_none_match=True)
        assert _read(store, f"{prefix}a") == b"first"

    def test_if_match_succeeds_with_current_etag(self, store: ArtifactStore, prefix: str) -> None:
        etag = store.put(f"{prefix}a", BytesIO(b"one"))
        store.put(f"{prefix}a", BytesIO(b"two"), if_match=etag)
        assert _read(store, f"{prefix}a") == b"two"

    def test_if_match_fails_with_stale_etag(self, store: ArtifactStore, prefix: str) -> None:
        stale = store.put(f"{prefix}a", BytesIO(b"one"))
        store.put(f"{prefix}a", BytesIO(b"two"))
        with pytest.raises(PreconditionFailedError):
            store.put(f"{prefix}a", BytesIO(b"three"), if_match=stale)
        assert _read(store, f"{prefix}a") == b"two"

    def test_if_match_fails_on_missing_key(self, store: ArtifactStore, prefix: str) -> None:
        with pytest.raises(PreconditionFailedError):
            store.put(f"{prefix}a", BytesIO(b"x"), if_match=ETag('"0"'))
        with pytest.raises(ObjectNotFoundError):
            store.head(f"{prefix}a")

    def test_only_one_of_two_racing_writers_wins(self, store: ArtifactStore, prefix: str) -> None:
        base = store.put(f"{prefix}a", BytesIO(b"base"))
        store.put(f"{prefix}a", BytesIO(b"writer-1"), if_match=base)
        with pytest.raises(PreconditionFailedError):
            store.put(f"{prefix}a", BytesIO(b"writer-2"), if_match=base)
        assert _read(store, f"{prefix}a") == b"writer-1"

    @pytest.mark.parametrize("round_", range(ROUNDS))
    def test_concurrent_creates_have_one_winner(
        self, store: ArtifactStore, prefix: str, round_: int
    ) -> None:
        key = f"{prefix}create-{round_}"
        winners = _race(lambda i: store.put(key, BytesIO(f"w{i}".encode()), if_none_match=True))
        assert len(winners) == 1
        assert _read(store, key) == f"w{winners[0]}".encode()

    @pytest.mark.parametrize("round_", range(ROUNDS))
    def test_concurrent_compare_and_swap_has_one_winner(
        self, store: ArtifactStore, prefix: str, round_: int
    ) -> None:
        key = f"{prefix}cas-{round_}"
        base = store.put(key, BytesIO(b"base"))
        winners = _race(lambda i: store.put(key, BytesIO(f"w{i}".encode()), if_match=base))
        assert len(winners) == 1
        assert _read(store, key) == f"w{winners[0]}".encode()

    def test_list_returns_prefix_matches_in_key_order(
        self, store: ArtifactStore, prefix: str
    ) -> None:
        for key in ("b/2", "a/1", "b/1", "c"):
            store.put(f"{prefix}{key}", BytesIO(key.encode()))
        listed = [info.key for info in store.list(f"{prefix}b/")]
        assert listed == [f"{prefix}b/1", f"{prefix}b/2"]
        assert [info.key for info in store.list(f"{prefix}none/")] == []

    def test_delete_removes_and_is_idempotent(self, store: ArtifactStore, prefix: str) -> None:
        store.put(f"{prefix}a", BytesIO(b"x"))
        store.delete(f"{prefix}a")
        store.delete(f"{prefix}a")
        with pytest.raises(ObjectNotFoundError):
            store.head(f"{prefix}a")

    def test_delete_removes_many_keys_and_skips_missing_ones(
        self, store: ArtifactStore, prefix: str
    ) -> None:
        keys = [f"{prefix}many/{n}" for n in range(3)]
        for key in keys:
            store.put(key, BytesIO(b"x"))
        store.put(f"{prefix}kept", BytesIO(b"x"))
        store.delete(*keys, f"{prefix}missing")
        assert [info.key for info in store.list(prefix)] == [f"{prefix}kept"]

    def test_deleting_no_keys_does_nothing(self, store: ArtifactStore, prefix: str) -> None:
        store.put(f"{prefix}a", BytesIO(b"x"))
        store.delete()
        assert store.head(f"{prefix}a").size == 1

    def test_if_match_and_if_none_match_are_exclusive(
        self, store: ArtifactStore, prefix: str
    ) -> None:
        etag = store.put(f"{prefix}a", BytesIO(b"x"))
        with pytest.raises(ValueError, match="mutually exclusive"):
            store.put(f"{prefix}a", BytesIO(b"y"), if_match=etag, if_none_match=True)
