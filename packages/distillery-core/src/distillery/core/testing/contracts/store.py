"""Conformance suite for ``ArtifactStore`` (ADR-0026).

Subclass ``ArtifactStoreContract`` and provide a ``store`` fixture that yields an empty store,
or a store under a prefix nothing else writes to, given by the ``prefix`` fixture.
"""

from datetime import UTC
from io import BytesIO

import pytest

from distillery.core.api.store import (
    ArtifactStore,
    ETag,
    ObjectNotFoundError,
    PreconditionFailedError,
)


def _read(store: ArtifactStore, key: str) -> bytes:
    body, _ = store.get(key)
    return body.read()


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

    def test_head_reports_metadata(self, store: ArtifactStore, prefix: str) -> None:
        etag = store.put(f"{prefix}a", BytesIO(b"12345"))
        info = store.head(f"{prefix}a")
        assert (info.key, info.etag, info.size) == (f"{prefix}a", etag, 5)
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
        with pytest.raises((PreconditionFailedError, ObjectNotFoundError)):
            store.put(f"{prefix}a", BytesIO(b"x"), if_match=ETag('"0"'))
        with pytest.raises(ObjectNotFoundError):
            store.head(f"{prefix}a")

    def test_only_one_of_two_racing_writers_wins(self, store: ArtifactStore, prefix: str) -> None:
        base = store.put(f"{prefix}a", BytesIO(b"base"))
        store.put(f"{prefix}a", BytesIO(b"writer-1"), if_match=base)
        with pytest.raises(PreconditionFailedError):
            store.put(f"{prefix}a", BytesIO(b"writer-2"), if_match=base)
        assert _read(store, f"{prefix}a") == b"writer-1"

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

    def test_conditional_delete(self, store: ArtifactStore, prefix: str) -> None:
        stale = store.put(f"{prefix}a", BytesIO(b"one"))
        current = store.put(f"{prefix}a", BytesIO(b"two"))
        with pytest.raises(PreconditionFailedError):
            store.delete(f"{prefix}a", if_match=stale)
        store.delete(f"{prefix}a", if_match=current)
        with pytest.raises(ObjectNotFoundError):
            store.head(f"{prefix}a")
