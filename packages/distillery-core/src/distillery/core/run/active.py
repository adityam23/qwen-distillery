"""Markers of the runs the watcher looks after (``layout.active_marker``).

Written when a run is created or resumed, removed when the run has nothing left to do, so the
watcher lists one small prefix instead of every run's files.
"""

from io import BytesIO

from distillery.core.api.ids import RunId
from distillery.core.api.store import ArtifactStore, ObjectNotFoundError
from distillery.core.run import layout


class ActiveRuns:
    def __init__(self, store: ArtifactStore) -> None:
        self._store = store

    def add(self, run_id: RunId) -> None:
        self._store.put(layout.active_marker(run_id), BytesIO(b""))

    def remove(self, run_id: RunId) -> None:
        self._store.delete(layout.active_marker(run_id))

    def contains(self, run_id: RunId) -> bool:
        try:
            self._store.head(layout.active_marker(run_id))
        except ObjectNotFoundError:
            return False
        return True

    def list(self) -> list[RunId]:
        return [
            layout.run_of_active_marker(info.key) for info in self._store.list(layout.ACTIVE_RUNS)
        ]
