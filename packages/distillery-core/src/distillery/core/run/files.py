"""Copying directory trees between local disk and the store."""

import hashlib
import io
import shutil
from collections.abc import Buffer
from pathlib import Path
from typing import BinaryIO

from distillery.core.api._model import ApiModel
from distillery.core.api.store import ArtifactStore


class FileEntry(ApiModel):
    path: str
    """Relative to the uploaded directory, with ``/`` separators."""
    size: int
    sha256: str


def upload_tree(store: ArtifactStore, local: Path, prefix: str) -> tuple[FileEntry, ...]:
    """Upload every file under ``local`` to ``prefix`` and return what was uploaded, by path.
    Each file is read once: its digest and size come from the bytes the store read."""
    entries: list[FileEntry] = []
    for file in sorted(p for p in local.rglob("*") if p.is_file()):
        relative = file.relative_to(local).as_posix()
        with file.open("rb") as data:
            reader = _Hashing(data)
            store.put(f"{prefix}{relative}", io.BufferedReader(reader))
        entries.append(FileEntry(path=relative, size=reader.size, sha256=reader.digest.hexdigest()))
    return tuple(entries)


def download_tree(store: ArtifactStore, prefix: str, local: Path) -> None:
    """Download every object under ``prefix`` into ``local``, keeping relative paths."""
    for info in store.list(prefix):
        download_file(store, info.key, local, info.key.removeprefix(prefix))


def download_file(store: ArtifactStore, key: str, local: Path, relative: str) -> Path:
    """Download the object ``key`` to ``relative`` under ``local`` and return its path. Raises
    ``ValueError`` when the path would be outside ``local``."""
    target = local / relative
    if not target.resolve().is_relative_to(local.resolve()):
        raise ValueError(f"refusing to write {key!r} outside {local}")
    target.parent.mkdir(parents=True, exist_ok=True)
    body, _ = store.get(key)
    with target.open("wb") as out:
        shutil.copyfileobj(body, out)
    return target


def delete_tree(store: ArtifactStore, prefix: str) -> None:
    store.delete(*[info.key for info in store.list(prefix)])


class _Hashing(io.RawIOBase):
    """Reads ``source`` and keeps the digest and size of what was read."""

    def __init__(self, source: BinaryIO) -> None:
        self._source = source
        self.digest = hashlib.sha256()
        self.size = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Buffer) -> int:
        view = memoryview(buffer).cast("B")
        chunk = self._source.read(len(view))
        view[: len(chunk)] = chunk
        self.digest.update(chunk)
        self.size += len(chunk)
        return len(chunk)
