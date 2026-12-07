"""The ArtifactStore interface (ADR-0005, ADR-0020, ADR-0026).

The store is the authoritative record of run state (ADR-0004). Run-state correctness rests on
conditional writes, so every implementation must pass the conformance suite in
``distillery.core.testing.contracts.store``.
"""

from collections.abc import Iterator
from datetime import datetime
from typing import BinaryIO, NewType, Protocol

from distillery.core.api._model import ApiModel

ETag = NewType("ETag", str)
"""Opaque version tag of a stored object. Compared for equality only."""


class ObjectInfo(ApiModel):
    """Metadata of a stored object."""

    key: str
    etag: ETag
    size: int
    last_modified: datetime
    """Set by the store, not by the writer, so it is safe to compare across nodes."""


class StoreError(Exception):
    """Base class of ArtifactStore errors."""


class ObjectNotFoundError(StoreError):
    """The requested key does not exist."""


class PreconditionFailedError(StoreError):
    """A conditional write lost: the object changed, exists, or is missing."""


class NotModifiedError(StoreError):
    """A conditional read found the object unchanged: it still has the ETag the reader holds."""


class ArtifactStore(Protocol):
    """An S3-like object store with conditional writes."""

    def put(
        self,
        key: str,
        data: BinaryIO,
        *,
        if_match: ETag | None = None,
        if_none_match: bool = False,
    ) -> ETag:
        """Store ``data`` under ``key`` and return the new ETag.

        With ``if_none_match`` the write succeeds only if the key does not exist. With
        ``if_match`` it succeeds only if the key exists with that ETag. Otherwise
        ``PreconditionFailedError`` is raised and the stored object is unchanged.
        """
        ...

    def get(self, key: str, *, if_none_match: ETag | None = None) -> tuple[BinaryIO, ETag]:
        """Return the object's content and ETag, or raise ``ObjectNotFoundError``.

        With ``if_none_match`` the object is sent only if its ETag differs; if it still has
        that ETag, ``NotModifiedError`` is raised without sending it.
        """
        ...

    def head(self, key: str) -> ObjectInfo:
        """Return the object's metadata, or raise ``ObjectNotFoundError``."""
        ...

    def list(self, prefix: str) -> Iterator[ObjectInfo]:
        """Yield every object whose key starts with ``prefix``, in key order."""
        ...

    def delete(self, *keys: str) -> None:
        """Delete every key in ``keys``, in as few requests as the store allows. A missing key
        is skipped."""
        ...
