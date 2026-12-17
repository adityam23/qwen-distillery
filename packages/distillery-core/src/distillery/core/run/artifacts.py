"""Stage outputs and the cache index (ADR-0004).

A stage's outputs are uploaded to ``layout.artifact_files``, then committed by writing their
manifest at ``layout.manifest`` with if-none-match. That manifest is the commit point: outputs
without one are an unfinished upload, and a later stage with the same key reuses them. Input
files the stage carried (``Carried``) are outputs too, which the manifest names where their
input's outputs hold them, so they are never uploaded again (ADR-0066). Nothing deletes
committed outputs, so those references stay valid.
"""

import hashlib
from collections.abc import Collection, Iterable, Mapping
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path

from distillery.core.api._model import ApiModel
from distillery.core.api.clock import Clock, system_clock
from distillery.core.api.documents import find_document, put_document
from distillery.core.api.ids import RunId, StageKey, StageName
from distillery.core.api.stage import StageKind
from distillery.core.api.store import ArtifactStore, PreconditionFailedError
from distillery.core.run import layout
from distillery.core.run.files import FileEntry, download_file, upload_tree
from distillery.core.run.plan import StageSpec
from distillery.core.run.state import RunState


class ArtifactFile(FileEntry):
    stored_in: StageKey | None = None
    """The stage whose outputs hold the file in the store, for a file carried from an input;
    ``None`` for one the stage wrote."""


class ArtifactManifest(ApiModel):
    stage_key: StageKey
    kind: StageKind
    content_hash: str
    """Hash of the file list and file hashes. Later stages' keys are built from it."""
    files: tuple[ArtifactFile, ...]
    input_hashes: tuple[str, ...]
    """Content hashes of the inputs this output was made from (lineage)."""
    run_id: RunId
    stage: StageName
    """The run and stage that produced it. Later runs may reuse it from the cache."""
    created_at: datetime


def content_hashes(manifests: Mapping[StageName, ArtifactManifest]) -> list[str]:
    """The content hashes of a stage's inputs, which its stage key and lineage are built from."""
    return [manifest.content_hash for manifest in manifests.values()]


class InputMissingError(Exception):
    """A stage needs another stage's outputs, and they are not committed."""


def carried_files(
    paths: Iterable[Path],
    inputs: Mapping[str, Path],
    manifests: Mapping[StageName, ArtifactManifest],
) -> list[ArtifactFile]:
    """The files at ``paths``, each under the directory ``inputs`` gives an input, as outputs
    kept where that input's outputs hold them. Raises ``ValueError`` for a path that is not one
    of an input's files."""
    by_path: dict[str, dict[str, ArtifactFile]] = {
        need: {f.path: f for f in manifest.files} for need, manifest in manifests.items()
    }

    def carried(path: Path) -> ArtifactFile:
        for need, root in inputs.items():
            if path.is_relative_to(root):
                file = by_path[need].get(path.relative_to(root).as_posix())
                if file is not None:
                    stored_in = file.stored_in or manifests[StageName(need)].stage_key
                    return file.model_copy(update={"stored_in": stored_in})
        raise ValueError(f"carried {path}, which is not a file of an input")

    return [carried(path) for path in paths]


class ArtifactCache:
    def __init__(self, store: ArtifactStore, clock: Clock = system_clock) -> None:
        self._store = store
        self._clock = clock

    def get(self, stage_key: StageKey) -> ArtifactManifest | None:
        """The committed outputs of ``stage_key``, or ``None`` on a cache miss."""
        return find_document(self._store, layout.manifest(stage_key), ArtifactManifest)

    def inputs(self, spec: StageSpec, state: RunState) -> dict[StageName, ArtifactManifest]:
        """The committed outputs of each stage ``spec`` needs, in the order of its needs.

        Raises ``InputMissingError`` if one is not committed.
        """
        inputs: dict[StageName, ArtifactManifest] = {}
        for need in spec.needs:
            key = state.stage(need).stage_key
            manifest = self.get(key) if key is not None else None
            if manifest is None:
                raise InputMissingError(f"no committed output for input {need!r}")
            inputs[need] = manifest
        return inputs

    def commit(
        self,
        stage_key: StageKey,
        local: Path,
        *,
        kind: StageKind,
        inputs: Mapping[StageName, ArtifactManifest],
        run_id: RunId,
        stage: StageName,
        carried: Collection[ArtifactFile],
    ) -> ArtifactManifest:
        """Upload ``local`` and commit it with the ``carried`` input files as the outputs of
        ``stage_key``. Raises ``ValueError`` for a path both in ``local`` and carried.

        If another attempt committed the same key first, its manifest is returned: equal keys
        mean equal work, so either result is valid.
        """
        written = upload_tree(self._store, local, layout.artifact_files(stage_key))
        if both := sorted({f.path for f in written} & {f.path for f in carried}):
            raise ValueError(f"the stage both wrote and carried {', '.join(both)}")
        own = [ArtifactFile(path=f.path, size=f.size, sha256=f.sha256) for f in written]
        files = tuple(sorted([*own, *carried], key=lambda f: f.path))
        manifest = ArtifactManifest(
            stage_key=stage_key,
            kind=kind,
            content_hash=_content_hash(files),
            files=files,
            input_hashes=tuple(sorted(content_hashes(inputs))),
            run_id=run_id,
            stage=stage,
            created_at=self._clock(),
        )
        try:
            put_document(self._store, layout.manifest(stage_key), manifest, if_none_match=True)
        except PreconditionFailedError:
            existing = self.get(stage_key)
            if existing is None:  # pragma: no cover - the manifest is never deleted
                raise
            return existing
        return manifest

    def download(
        self, manifest: ArtifactManifest, local: Path, unread: Collection[str] = ()
    ) -> None:
        """Download the outputs ``manifest`` commits into ``local``, but those whose paths match
        a pattern of ``unread``."""
        for f in manifest.files:
            if not any(fnmatch(f.path, pattern) for pattern in unread):
                key = layout.artifact_files(f.stored_in or manifest.stage_key) + f.path
                download_file(self._store, key, local, f.path)


def _content_hash(files: Iterable[FileEntry]) -> str:
    listing = "\n".join(f"{f.path}\0{f.sha256}" for f in files)
    return hashlib.sha256(listing.encode()).hexdigest()
