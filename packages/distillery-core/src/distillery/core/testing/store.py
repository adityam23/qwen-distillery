"""In-memory ArtifactStore with the same conditional-write semantics as S3."""

import hashlib
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from typing import BinaryIO

from distillery.core.api.clock import Clock, system_clock
from distillery.core.api.store import (
    ETag,
    ObjectInfo,
    ObjectNotFoundError,
    PreconditionFailedError,
)


@dataclass(frozen=True, slots=True)
class _Object:
    data: bytes
    etag: ETag
    last_modified: datetime


class InMemoryStore:
    """Thread-safe in-memory ArtifactStore.

    ETags are content hashes, as in S3, so tests see the same behaviour a real store shows.
    """

    def __init__(self, clock: Clock = system_clock) -> None:
        self._clock = clock
        self._objects: dict[str, _Object] = {}
        self._lock = threading.Lock()

    def put(
        self,
        key: str,
        data: BinaryIO,
        *,
        if_match: ETag | None = None,
        if_none_match: bool = False,
    ) -> ETag:
        if if_match is not None and if_none_match:
            raise ValueError("if_match and if_none_match are mutually exclusive")
        content = data.read()
        etag = ETag(f'"{hashlib.md5(content, usedforsecurity=False).hexdigest()}"')
        with self._lock:
            current = self._objects.get(key)
            if if_none_match and current is not None:
                raise PreconditionFailedError(key)
            if if_match is not None and (current is None or current.etag != if_match):
                raise PreconditionFailedError(key)
            self._objects[key] = _Object(content, etag, self._clock())
        return etag

    def get(self, key: str) -> tuple[BinaryIO, ETag]:
        obj = self._find(key)
        return BytesIO(obj.data), obj.etag

    def head(self, key: str) -> ObjectInfo:
        return self._info(key, self._find(key))

    def list(self, prefix: str) -> Iterator[ObjectInfo]:
        with self._lock:
            snapshot = sorted((k, o) for k, o in self._objects.items() if k.startswith(prefix))
        for key, obj in snapshot:
            yield self._info(key, obj)

    def delete(self, key: str, *, if_match: ETag | None = None) -> None:
        with self._lock:
            current = self._objects.get(key)
            if if_match is not None and (current is None or current.etag != if_match):
                raise PreconditionFailedError(key)
            self._objects.pop(key, None)

    def _find(self, key: str) -> _Object:
        with self._lock:
            obj = self._objects.get(key)
        if obj is None:
            raise ObjectNotFoundError(key)
        return obj

    @staticmethod
    def _info(key: str, obj: _Object) -> ObjectInfo:
        return ObjectInfo(
            key=key, etag=obj.etag, size=len(obj.data), last_modified=obj.last_modified
        )
