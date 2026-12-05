"""A stage's checkpoints in the store (ADR-0012).

Each checkpoint is uploaded to its own prefix (``RunLayout.checkpoint``), then the stage's
latest-checkpoint pointer is moved to it, then the previous checkpoint is deleted. A new attempt
of the stage continues from the pointer. Keeping the best checkpoint by eval score comes with
eval.

Only the stage's live attempt saves checkpoints, so after its first save a ``Checkpoints`` knows
the previous checkpoint without reading the pointer.
"""

from pathlib import Path

from pydantic import Field

from distillery.core.api._model import ApiModel
from distillery.core.api.ids import RunId, StageName
from distillery.core.api.store import ArtifactStore
from distillery.core.run.documents import find_document, put_document
from distillery.core.run.files import delete_tree, download_tree, upload_tree
from distillery.core.run.layout import RunLayout


class CheckpointPointer(ApiModel):
    step: int = Field(ge=0)


class Checkpoints:
    def __init__(self, store: ArtifactStore, run_id: RunId, stage: StageName) -> None:
        self._store = store
        self._layout = RunLayout(run_id)
        self._stage = stage
        self._saved: int | None = None

    def latest(self) -> int | None:
        """The step of the latest checkpoint, or ``None`` if there is none."""
        pointer = find_document(
            self._store, self._layout.latest_checkpoint(self._stage), CheckpointPointer
        )
        return None if pointer is None else pointer.step

    def save(self, step: int, local: Path) -> None:
        """Upload the checkpoint in ``local`` and make it the latest."""
        previous = self.latest() if self._saved is None else self._saved
        upload_tree(self._store, local, self._prefix(step))
        pointer = CheckpointPointer(step=step)
        put_document(self._store, self._layout.latest_checkpoint(self._stage), pointer)
        self._saved = step
        if previous is not None and previous != step:
            delete_tree(self._store, self._prefix(previous))

    def download_latest(self, local: Path) -> int | None:
        """Download the latest checkpoint into ``local`` and return its step."""
        step = self.latest()
        if step is not None:
            download_tree(self._store, self._prefix(step), local)
        return step

    def _prefix(self, step: int) -> str:
        return self._layout.checkpoint(self._stage, step)
