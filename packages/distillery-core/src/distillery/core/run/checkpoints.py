"""A stage's checkpoints in the store (ADR-0012).

A checkpoint is a manifest of its files, each stored once as a blob named by its SHA-256 under
the attempt that uploaded it (``RunLayout.checkpoint_blob``). Saving a checkpoint uploads only
the blobs that no recorded checkpoint holds yet, then the manifest, then records it as the
stage's latest in ``state.json`` by conditional write, then deletes the manifest it replaced and
the blobs only that manifest named. A file that did not change since the last checkpoint, such
as a segment of finished work, is so uploaded once however many checkpoints hold it, including
those of a later attempt that continued from it.

Only the stage's live attempt can record a checkpoint, so a node that outlived its attempt
cannot move the stage back to an older checkpoint, and it never deletes one: it deletes only
its own new blobs and manifest, which nothing refers to. Keeping the best checkpoint by eval
score comes with eval.
"""

import hashlib
import io
from pathlib import Path

from distillery.core.api._model import ApiModel
from distillery.core.api.files import files_under
from distillery.core.api.ids import AttemptId, StageName
from distillery.core.run.files import FileEntry, download_file
from distillery.core.run.layout import RunLayout
from distillery.core.run.repository import RunRepository
from distillery.core.run.state import StageCheckpoint, StaleAttemptError

type _FileIdentity = tuple[int, int, int, int]
"""A file's device, inode, size and modification time: the same for every hard link to it, and
different once it is written again."""


class CheckpointFile(FileEntry):
    attempt_id: AttemptId
    """The attempt whose blobs hold the file's content."""


class CheckpointManifest(ApiModel):
    files: tuple[CheckpointFile, ...]


class Checkpoints:
    def __init__(self, repo: RunRepository, stage: StageName) -> None:
        self._store = repo.store
        self._repo = repo
        self._layout = RunLayout(repo.run_id)
        self._stage = stage
        self._digests: dict[_FileIdentity, str] = {}
        """The SHA-256 of each file already read, so a file is hashed once per node."""
        self._stored: tuple[StageCheckpoint, CheckpointManifest] | None = None
        """The latest recorded checkpoint this node knows, with its manifest."""

    def latest(self) -> StageCheckpoint | None:
        """The stage's latest checkpoint, or ``None`` if it has none."""
        return self._repo.state().stage(self._stage).checkpoint

    def save(self, attempt_id: AttemptId, step: int, local: Path) -> bool:
        """Upload the checkpoint in ``local``, make it the stage's latest and return ``True``.

        A checkpoint no newer than the latest, whichever attempt made it, is not uploaded and
        ``False`` is returned: an attempt never writes over the files of the checkpoint a new
        attempt may be restoring, and one that started over instead of resuming never replaces
        the newer checkpoint. Raises ``StaleAttemptError`` if ``attempt_id`` is not the stage's
        live attempt, before the upload, or after it, once its new blobs and manifest are
        deleted, if it stopped being live meanwhile.

        Only the live attempt records checkpoints, so the latest checkpoint read before the
        upload is still the one this upload replaces.
        """
        state = self._repo.state()
        if not state.is_live_attempt(self._stage, attempt_id):
            raise StaleAttemptError(f"{self._stage}/{attempt_id} is not an active attempt")
        if not state.is_newer_checkpoint(self._stage, step):
            return False
        previous = state.stage(self._stage).checkpoint
        held = self._manifest(previous)
        stored = {entry.sha256: entry.attempt_id for entry in held.files}
        uploaded: list[str] = []
        files: list[CheckpointFile] = []
        for path in files_under(local):
            identity = _identity(path)
            digest = self._digest(path, identity)
            if digest not in stored:
                key = self._layout.checkpoint_blob(self._stage, attempt_id, digest)
                with path.open("rb") as data:
                    self._store.put(key, data)
                uploaded.append(key)
                stored[digest] = attempt_id
            files.append(
                CheckpointFile(
                    path=path.relative_to(local).as_posix(),
                    size=identity[2],
                    sha256=digest,
                    attempt_id=stored[digest],
                )
            )
        manifest = CheckpointManifest(files=tuple(files))
        manifest_key = self._layout.checkpoint(self._stage, attempt_id, step)
        self._store.put(manifest_key, io.BytesIO(manifest.model_dump_json().encode()))
        try:
            self._repo.update(
                lambda s: s.record_checkpoint(self._stage, attempt_id=attempt_id, step=step)
            )
        except StaleAttemptError:
            self._store.delete(manifest_key, *uploaded)
            raise
        checkpoint = StageCheckpoint(attempt_id=attempt_id, step=step)
        self._stored = (checkpoint, manifest)
        if previous is not None:
            kept = {self._blob(entry) for entry in manifest.files}
            dropped = {self._blob(entry) for entry in held.files} - kept
            self._store.delete(self._manifest_key(previous), *sorted(dropped))
        return True

    def download_latest(self, local: Path) -> int | None:
        """Download the latest checkpoint into ``local`` and return its step."""
        latest = self.latest()
        if latest is None:
            return None
        for entry in self._manifest(latest).files:
            target = download_file(self._store, self._blob(entry), local, entry.path)
            self._digests[_identity(target)] = entry.sha256
        return latest.step

    def _manifest(self, checkpoint: StageCheckpoint | None) -> CheckpointManifest:
        """The manifest of ``checkpoint``, read from the store unless this node recorded it."""
        if checkpoint is None:
            return CheckpointManifest(files=())
        if self._stored is not None and self._stored[0] == checkpoint:
            return self._stored[1]
        body, _ = self._store.get(self._manifest_key(checkpoint))
        manifest = CheckpointManifest.model_validate_json(body.read())
        self._stored = (checkpoint, manifest)
        return manifest

    def _digest(self, path: Path, identity: _FileIdentity) -> str:
        if identity not in self._digests:
            with path.open("rb") as data:
                self._digests[identity] = hashlib.file_digest(data, "sha256").hexdigest()
        return self._digests[identity]

    def _blob(self, entry: CheckpointFile) -> str:
        return self._layout.checkpoint_blob(self._stage, entry.attempt_id, entry.sha256)

    def _manifest_key(self, checkpoint: StageCheckpoint) -> str:
        return self._layout.checkpoint(self._stage, checkpoint.attempt_id, checkpoint.step)


def _identity(path: Path) -> _FileIdentity:
    stat = path.stat()
    return (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
