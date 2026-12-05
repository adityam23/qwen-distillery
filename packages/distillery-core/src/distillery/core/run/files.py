"""Copying directory trees between local disk and the store."""

import hashlib
from pathlib import Path

from distillery.core.api._model import ApiModel
from distillery.core.api.store import ArtifactStore


class FileEntry(ApiModel):
    path: str
    """Relative to the uploaded directory, with ``/`` separators."""
    size: int
    sha256: str


def upload_tree(store: ArtifactStore, local: Path, prefix: str) -> tuple[FileEntry, ...]:
    """Upload every file under ``local`` to ``prefix`` and return what was uploaded, by path."""
    entries: list[FileEntry] = []
    for file in sorted(p for p in local.rglob("*") if p.is_file()):
        relative = file.relative_to(local).as_posix()
        digest = hashlib.sha256()
        with file.open("rb") as data:
            for chunk in iter(lambda: data.read(1 << 20), b""):
                digest.update(chunk)
        with file.open("rb") as data:
            store.put(f"{prefix}{relative}", data)
        entries.append(
            FileEntry(path=relative, size=file.stat().st_size, sha256=digest.hexdigest())
        )
    return tuple(entries)


def download_tree(store: ArtifactStore, prefix: str, local: Path) -> None:
    """Download every object under ``prefix`` into ``local``, keeping relative paths."""
    for info in store.list(prefix):
        target = local / info.key.removeprefix(prefix)
        if not target.resolve().is_relative_to(local.resolve()):
            raise ValueError(f"refusing to write {info.key!r} outside {local}")
        target.parent.mkdir(parents=True, exist_ok=True)
        body, _ = store.get(info.key)
        target.write_bytes(body.read())


def delete_tree(store: ArtifactStore, prefix: str) -> None:
    for info in list(store.list(prefix)):
        store.delete(info.key)
