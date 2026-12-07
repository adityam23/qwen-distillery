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
    NotModifiedError,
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
        ``requests`` records each request as ``(method, key or prefix)``, for tests that count them.
    A conditional ``get`` that finds the object unchanged is recorded as ``"not modified"``.
    """

    def __init__(self, clock: Clock = system_clock) -> None:
        self._clock = clock
        self._objects: dict[str, _Object] = {}
        self._lock = threading.Lock()
        self.requests: list[tuple[str, str]] = []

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
        self._record("put", key)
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

    def get(self, key: str, *, if_none_match: ETag | None = None) -> tuple[BinaryIO, ETag]:
        obj = self._find(key, "get")
        if obj.etag == if_none_match:
            self._record("not modified", key)
            raise NotModifiedError(key)
        self._record("get", key)
        return BytesIO(obj.data), obj.etag

    def head(self, key: str) -> ObjectInfo:
        obj = self._find(key, "head")
        self._record("head", key)
        return self._info(key, obj)

    def list(self, prefix: str) -> Iterator[ObjectInfo]:
        self._record("list", prefix)
        with self._lock:
            snapshot = sorted((k, o) for k, o in self._objects.items() if k.startswith(prefix))
        for key, obj in snapshot:
            yield self._info(key, obj)

    def delete(self, *keys: str) -> None:
        if keys:
            self._record("delete", ",".join(keys))
        with self._lock:
            for key in keys:
                self._objects.pop(key, None)

    def _record(self, method: str, target: str) -> None:
        with self._lock:
            self.requests.append((method, target))

    def _find(self, key: str, method: str) -> _Object:
        with self._lock:
            obj = self._objects.get(key)
        if obj is None:
            self._record(method, key)
            raise ObjectNotFoundError(key)
        return obj

    @staticmethod
    def _info(key: str, obj: _Object) -> ObjectInfo:
        return ObjectInfo(
            key=key, etag=obj.etag, size=len(obj.data), last_modified=obj.last_modified
        )
