"""Every key the platform writes in the ArtifactStore (ADR-0004), in one place.

- ``active/<run_id>``: a marker per run the watcher looks after.
- ``claim.json``: the run that may spend, one at a time (ADR-0047).
- ``runs/<run_id>/``: the run, see ``RunLayout``.
- ``artifacts/<stage_key>/files/``: a stage's committed outputs.
- ``cache/<stage_key>.json``: the manifest that commits those outputs.
- ``teacher/completions/<sha256>.json``: a teacher completion kept for later runs, whose key
  ``distillery.core.api.teacher`` builds, since stage processes keep them.

Nothing else builds a store key, so the layout can only change here and there.
"""

from dataclasses import dataclass
from typing import Final

from distillery.core.api.ids import AttemptId, RunId, StageKey, StageName

ACTIVE_RUNS: Final = "active/"

RUN_CLAIM: Final = "claim.json"


def active_marker(run_id: RunId) -> str:
    return f"{ACTIVE_RUNS}{run_id}"


def run_of_active_marker(key: str) -> RunId:
    return RunId(key.removeprefix(ACTIVE_RUNS))


def manifest(stage_key: StageKey) -> str:
    return f"cache/{stage_key}.json"


def artifact_files(stage_key: StageKey) -> str:
    return f"artifacts/{stage_key}/files/"


@dataclass(frozen=True, slots=True)
class RunLayout:
    """The keys of one run, all under ``runs/<run_id>/``."""

    run_id: RunId

    @property
    def root(self) -> str:
        return f"runs/{self.run_id}/"

    @property
    def plan(self) -> str:
        """Written once, when the run is created."""
        return f"{self.root}plan.json"

    @property
    def state(self) -> str:
        """Changed only by conditional write."""
        return f"{self.root}state.json"

    def event(self, number: int) -> str:
        """The run's event ``number``, counting from 0 in the order they happened."""
        return f"{self.root}events/{number:010d}.json"

    @property
    def ledger(self) -> str:
        return f"{self.root}ledger/"

    @property
    def notified(self) -> str:
        """How many events the watcher has sent to the notifiers."""
        return f"{self.root}notified.json"

    def log(self, stage: StageName, attempt_id: AttemptId, number: int) -> str:
        """Segment ``number`` of what one attempt's node logged, counting from 1."""
        return f"{self.root}logs/{stage}/{attempt_id}/{number:06d}.log"

    def lease(self, stage: StageName, attempt_id: AttemptId) -> str:
        """The heartbeat of one attempt."""
        return f"{self.root}leases/{stage}/{attempt_id}"

    def checkpoints(self, stage: StageName) -> str:
        return f"{self.root}stages/{stage}/checkpoints/"

    def checkpoint(self, stage: StageName, attempt_id: AttemptId, step: int) -> str:
        """The manifest of one checkpoint, under the attempt that uploaded it."""
        return f"{self.checkpoints(stage)}{attempt_id}/{step:012d}.json"

    def checkpoint_blob(self, stage: StageName, attempt_id: AttemptId, sha256: str) -> str:
        """A file of the stage's checkpoints, named by its content, under the attempt that
        uploaded it, so a node that outlived its attempt deletes only blobs of its own."""
        return f"{self.checkpoints(stage)}{attempt_id}/blobs/{sha256}"
