"""Stage outputs and the cache index (ADR-0004).

A stage's outputs are uploaded to ``layout.artifact_files``, then committed by writing their
manifest at ``layout.manifest`` with if-none-match. That manifest is the commit point: outputs
without one are an unfinished upload, and a later stage with the same key reuses them.
"""

import hashlib
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path

from distillery.core.api._model import ApiModel
from distillery.core.api.clock import Clock, system_clock
from distillery.core.api.ids import RunId, StageKey, StageName
from distillery.core.api.stage import StageKind
from distillery.core.api.store import ArtifactStore, PreconditionFailedError
from distillery.core.run import layout
from distillery.core.run.documents import find_document, put_document
from distillery.core.run.files import FileEntry, download_tree, upload_tree
from distillery.core.run.plan import StageSpec
from distillery.core.run.state import RunState


class ArtifactManifest(ApiModel):
    stage_key: StageKey
    kind: StageKind
    content_hash: str
    """Hash of the file list and file hashes. Later stages' keys are built from it."""
    files: tuple[FileEntry, ...]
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
    ) -> ArtifactManifest:
        """Upload ``local`` as the outputs of ``stage_key`` and commit them.

        If another attempt committed the same key first, its manifest is returned: equal keys
        mean equal work, so either result is valid.
        """
        files = upload_tree(self._store, local, layout.artifact_files(stage_key))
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

    def download(self, manifest: ArtifactManifest, local: Path) -> None:
        download_tree(self._store, layout.artifact_files(manifest.stage_key), local)


def _content_hash(files: Iterable[FileEntry]) -> str:
    listing = "\n".join(f"{f.path}\0{f.sha256}" for f in files)
    return hashlib.sha256(listing.encode()).hexdigest()
