"""A tracker that records what it is sent."""

from collections.abc import Mapping
from datetime import datetime

from distillery.core.api.ids import RunId
from distillery.core.api.stage import StageStatus
from distillery.core.api.tracker import RunOutcome, StageRunInfo


class RecordedStage:
    """One stage's tracked run: the metrics it was sent by step, and how it ended."""

    def __init__(self, info: StageRunInfo, *, failing: bool) -> None:
        self.info = info
        self.metrics: list[tuple[int, dict[str, float]]] = []
        self.ended: StageStatus | None = None
        self._failing = failing

    def log_metrics(self, metrics: Mapping[str, float], *, step: int, time: datetime) -> None:  # noqa: ARG002
        if self._failing:
            raise ConnectionError("tracker unreachable")
        self.metrics.append((step, dict(metrics)))

    def end(self, status: StageStatus) -> None:
        if self._failing:
            raise ConnectionError("tracker unreachable")
        self.ended = status


class RecordingTracker:
    """Keeps every stage run it starts in ``stages`` and every run it ends in ``ended_runs``.

    With ``failing`` set, starting a stage and ending a run raise; with ``failing_stages`` set,
    the stage runs it starts raise on every write.
    """

    def __init__(self, *, failing: bool = False, failing_stages: bool = False) -> None:
        self.stages: list[RecordedStage] = []
        self.ended_runs: list[tuple[RunId, RunOutcome]] = []
        self.failing = failing
        self.failing_stages = failing_stages

    def start_stage(self, info: StageRunInfo) -> RecordedStage:
        if self.failing:
            raise ConnectionError("tracker unreachable")
        stage = RecordedStage(info, failing=self.failing_stages)
        self.stages.append(stage)
        return stage

    def end_run(self, run_id: RunId, outcome: RunOutcome) -> None:
        if self.failing:
            raise ConnectionError("tracker unreachable")
        self.ended_runs.append((run_id, outcome))
