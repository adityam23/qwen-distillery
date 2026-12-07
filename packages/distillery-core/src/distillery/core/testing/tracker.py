"""A tracker that records what it is sent, and keeps runs as a real tracker does."""

from collections.abc import Mapping
from datetime import datetime

from distillery.core.api.ids import RunId, StageName
from distillery.core.api.stage import StageStatus
from distillery.core.api.tracker import RunOutcome, StageRunInfo


class RecordedStage:
    """One stage's tracked run: the labels of its latest attempt, the metrics it was sent by
    step, and how it ended: with its own status, or with the outcome of the run that closed it.
    """

    def __init__(self, info: StageRunInfo, *, failing: bool) -> None:
        self.info = info
        self.metrics: list[tuple[int, dict[str, float]]] = []
        self.ended: StageStatus | RunOutcome | None = None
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

    Like a real tracker, a stage that starts again continues its run, and ending a pipeline's
    run closes its stage runs still open. With ``failing`` set, starting a stage and ending a run
    raise; with ``failing_stages`` set, the stage runs it starts raise on every write.
    """

    def __init__(self, *, failing: bool = False, failing_stages: bool = False) -> None:
        self.stages: list[RecordedStage] = []
        self.ended_runs: list[tuple[RunId, RunOutcome]] = []
        self.failing = failing
        self.failing_stages = failing_stages

    def start_stage(self, info: StageRunInfo) -> RecordedStage:
        if self.failing:
            raise ConnectionError("tracker unreachable")
        stage = self.stage(info.run_id, info.stage)
        if stage is None:
            stage = RecordedStage(info, failing=self.failing_stages)
            self.stages.append(stage)
        stage.info = info
        return stage

    def end_run(self, run_id: RunId, outcome: RunOutcome) -> None:
        if self.failing:
            raise ConnectionError("tracker unreachable")
        self.ended_runs.append((run_id, outcome))
        for stage in self.stages:
            if stage.info.run_id == run_id and stage.ended is None:
                stage.ended = outcome

    def stage(self, run_id: RunId, stage: StageName) -> RecordedStage | None:
        """The tracked run of ``stage``, if it was started."""
        return next(
            (s for s in self.stages if (s.info.run_id, s.info.stage) == (run_id, stage)), None
        )

    def metrics(self, run_id: RunId, stage: StageName, key: str) -> list[tuple[int, float]]:
        recorded = self.stage(run_id, stage)
        sent = [] if recorded is None else recorded.metrics
        return [(step, values[key]) for step, values in sent if key in values]

    def is_open(self, run_id: RunId, stage: StageName) -> bool:
        recorded = self.stage(run_id, stage)
        return recorded is not None and recorded.ended is None
