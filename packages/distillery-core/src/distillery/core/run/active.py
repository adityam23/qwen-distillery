"""Markers of the runs the watcher looks after: ``active/<run_id>``.

Written when a run is created or resumed, removed when the run has nothing left to do, so the
watcher lists one small prefix instead of every run's files.
"""

from io import BytesIO

from distillery.core.api.ids import RunId
from distillery.core.api.store import ArtifactStore

_PREFIX = "active/"


class ActiveRuns:
    def __init__(self, store: ArtifactStore) -> None:
        self._store = store

    def add(self, run_id: RunId) -> None:
        self._store.put(f"{_PREFIX}{run_id}", BytesIO(b""))

    def remove(self, run_id: RunId) -> None:
        self._store.delete(f"{_PREFIX}{run_id}")

    def list(self) -> list[RunId]:
        return [RunId(info.key.removeprefix(_PREFIX)) for info in self._store.list(_PREFIX)]
