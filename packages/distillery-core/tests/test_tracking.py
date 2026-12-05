import asyncio
import threading
from collections.abc import Mapping
from datetime import UTC, datetime

import pytest

from distillery.core.api import (
    AttemptId,
    RunId,
    RunOutcome,
    StageKey,
    StageKind,
    StageName,
    StageRunInfo,
    StageStatus,
)
from distillery.core.testing import RecordedStage, RecordingTracker
from distillery.core.tracking import StageTracking, end_run

T0 = datetime(2026, 1, 1, tzinfo=UTC)
INFO = StageRunInfo(
    run_id=RunId("r1"),
    stage=StageName("first"),
    attempt_id=AttemptId("a1"),
    kind=StageKind.NOOP,
    stage_key=StageKey("k1"),
    image="img",
)


def test_metrics_are_sent_in_order_before_the_run_ends() -> None:
    tracker = RecordingTracker()

    async def track() -> None:
        tracking = await StageTracking.open(tracker, INFO)
        for step in range(1, 4):
            tracking.log({"loss": 1 / step}, step=step, time=T0)
        tracking.log({}, step=4, time=T0)
        await tracking.end(StageStatus.SUCCEEDED)

    asyncio.run(track())
    [stage] = tracker.stages
    assert stage.info == INFO
    assert stage.metrics == [(1, {"loss": 1.0}), (2, {"loss": 0.5}), (3, {"loss": 1 / 3})]
    assert stage.ended is StageStatus.SUCCEEDED


@pytest.mark.parametrize("tracker", [None, RecordingTracker(failing=True)])
def test_a_stage_without_a_reachable_tracker_is_not_tracked(
    tracker: RecordingTracker | None,
) -> None:
    async def track() -> None:
        tracking = await StageTracking.open(tracker, INFO)
        tracking.log({"loss": 1.0}, step=1, time=T0)
        await tracking.end(StageStatus.FAILED)
        await tracking.close()

    asyncio.run(track())


def test_a_failing_tracked_run_does_not_stop_the_stage(caplog: pytest.LogCaptureFixture) -> None:
    tracker = RecordingTracker(failing_stages=True)

    async def track() -> None:
        tracking = await StageTracking.open(tracker, INFO)
        tracking.log({"loss": 1.0}, step=1, time=T0)
        await tracking.end(StageStatus.SUCCEEDED)

    asyncio.run(track())
    assert "could not send the metrics of step 1" in caplog.text
    assert "could not end the tracked run" in caplog.text


class _Stuck(RecordedStage):
    """Never finishes sending until released."""

    def __init__(self) -> None:
        super().__init__(INFO, failing=False)
        self.release = threading.Event()

    def log_metrics(self, metrics: Mapping[str, float], *, step: int, time: datetime) -> None:
        self.release.wait(timeout=10)
        super().log_metrics(metrics, step=step, time=time)


def test_metrics_are_dropped_while_the_tracker_is_behind(caplog: pytest.LogCaptureFixture) -> None:
    stage = _Stuck()

    async def track() -> None:
        tracking = StageTracking(stage, max_pending=1)
        tracking.log({"loss": 1.0}, step=1, time=T0)
        await asyncio.sleep(0.05)  # the sender takes step 1 and is stuck on it
        tracking.log({"loss": 0.5}, step=2, time=T0)
        tracking.log({"loss": 0.3}, step=3, time=T0)
        tracking.log({"loss": 0.2}, step=4, time=T0)
        stage.release.set()
        await tracking.end(StageStatus.SUCCEEDED)

    asyncio.run(asyncio.wait_for(track(), timeout=10))
    assert [step for step, _ in stage.metrics] == [1, 2]
    assert caplog.text.count("the tracker is behind; dropping metrics from step 3") == 1


def test_ending_gives_up_on_metrics_the_tracker_cannot_take(
    caplog: pytest.LogCaptureFixture,
) -> None:
    stage = _Stuck()

    async def track() -> None:
        tracking = StageTracking(stage)
        tracking.log({"loss": 1.0}, step=1, time=T0)
        tracking.log({"loss": 0.5}, step=2, time=T0)
        await asyncio.sleep(0.05)
        ending = asyncio.create_task(tracking.end(StageStatus.FAILED, timeout=0.05))
        await asyncio.sleep(0.2)
        stage.release.set()
        await ending

    asyncio.run(asyncio.wait_for(track(), timeout=10))
    assert "gave up sending 1 queued metrics" in caplog.text
    assert stage.ended is StageStatus.FAILED


def test_ending_a_run_is_best_effort(caplog: pytest.LogCaptureFixture) -> None:
    tracker = RecordingTracker()
    end_run(tracker, RunId("r1"), RunOutcome.STOPPED)
    end_run(None, RunId("r1"), RunOutcome.STOPPED)
    end_run(RecordingTracker(failing=True), RunId("r2"), RunOutcome.FAILED)
    assert tracker.ended_runs == [(RunId("r1"), RunOutcome.STOPPED)]
    assert "could not end the tracked run of r2" in caplog.text
