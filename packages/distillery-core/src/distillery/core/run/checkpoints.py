"""A stage's checkpoints in the store (ADR-0012).

Each checkpoint is uploaded under the attempt that made it (``RunLayout.checkpoint``), then
recorded as the stage's latest in ``state.json`` by conditional write, then the checkpoint it
replaced is deleted. A new attempt of the stage continues from the recorded one.

Only the stage's live attempt can record a checkpoint, so a node that outlived its attempt
cannot move the stage back to an older checkpoint, and it never deletes one: it deletes only
its own upload, which nothing refers to. Keeping the best checkpoint by eval score comes with
eval.
"""

from pathlib import Path

from distillery.core.api.ids import AttemptId, StageName
from distillery.core.run.files import delete_tree, download_tree, upload_tree
from distillery.core.run.layout import RunLayout
from distillery.core.run.repository import RunRepository
from distillery.core.run.state import StageCheckpoint, StaleAttemptError


class Checkpoints:
    def __init__(self, repo: RunRepository, stage: StageName) -> None:
        self._store = repo.store
        self._repo = repo
        self._layout = RunLayout(repo.run_id)
        self._stage = stage

    def latest(self) -> StageCheckpoint | None:
        """The stage's latest checkpoint, or ``None`` if it has none."""
        return self._repo.state().stage(self._stage).checkpoint

    def save(self, attempt_id: AttemptId, step: int, local: Path) -> bool:
        """Upload the checkpoint in ``local``, make it the stage's latest and return ``True``.

        A checkpoint no newer than the latest, whichever attempt made it, is not uploaded and
        ``False`` is returned: an attempt never writes over the files of the checkpoint a new
        attempt may be restoring, and one that started over instead of resuming never replaces
        the newer checkpoint. Raises ``StaleAttemptError`` if ``attempt_id`` is not the stage's
        live attempt, before the upload, or after it, once the upload is deleted, if it stopped
        being live meanwhile.

        Only the live attempt records checkpoints, so the latest checkpoint read before the
        upload is still the one this upload replaces.
        """
        state = self._repo.state()
        if not state.is_live_attempt(self._stage, attempt_id):
            raise StaleAttemptError(f"{self._stage}/{attempt_id} is not an active attempt")
        if not state.is_newer_checkpoint(self._stage, step):
            return False
        previous = state.stage(self._stage).checkpoint
        prefix = self._layout.checkpoint(self._stage, attempt_id, step)
        upload_tree(self._store, local, prefix)
        try:
            self._repo.update(
                lambda s: s.record_checkpoint(self._stage, attempt_id=attempt_id, step=step)
            )
        except StaleAttemptError:
            delete_tree(self._store, prefix)
            raise
        if previous is not None:
            delete_tree(self._store, self._prefix(previous))
        return True

    def download_latest(self, local: Path) -> int | None:
        """Download the latest checkpoint into ``local`` and return its step."""
        latest = self.latest()
        if latest is None:
            return None
        download_tree(self._store, self._prefix(latest), local)
        return latest.step

    def _prefix(self, checkpoint: StageCheckpoint) -> str:
        return self._layout.checkpoint(self._stage, checkpoint.attempt_id, checkpoint.step)
