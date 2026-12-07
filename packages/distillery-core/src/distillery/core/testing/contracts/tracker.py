"""Conformance suite for ``Tracker`` (ADR-0018).

``Tracker`` only writes, so the suite reads back what it recorded through a ``TrackerView``.
Subclass ``TrackerContract`` and provide:

- ``tracker``: the tracker under test;
- ``view``: a read of what ``tracker`` recorded.

Each test tracks a run of its own, named by the ``run_id`` fixture, so the suite can run
against a shared tracking server.
"""

import uuid
from typing import Protocol

import pytest

from distillery.core.api.ids import RunId, StageName
from distillery.core.api.stage import StageStatus
from distillery.core.api.tracker import RunOutcome, Tracker
from distillery.core.testing.samples import FIRST, SECOND, T0, stage_run_info


class TrackerView(Protocol):
    """What a tracker recorded, read back from where it records it."""

    def metrics(self, run_id: RunId, stage: StageName, key: str) -> list[tuple[int, float]]:
        """The ``(step, value)`` series of the metric logged as ``key`` in the stage's run, by
        step."""
        ...

    def is_open(self, run_id: RunId, stage: StageName) -> bool:
        """Whether the stage's run is tracked and not yet ended."""
        ...


class TrackerContract:
    """Behaviour every Tracker must show."""

    @pytest.fixture
    def run_id(self) -> RunId:
        return RunId(f"contract-{uuid.uuid4().hex[:12]}")

    def test_metrics_are_kept_by_step(
        self, tracker: Tracker, view: TrackerView, run_id: RunId
    ) -> None:
        stage = tracker.start_stage(stage_run_info(run_id))
        stage.log_metrics({"loss": 2.0, "lr": 0.1}, step=1, time=T0)
        stage.log_metrics({"loss": 1.5}, step=2, time=T0)
        assert view.metrics(run_id, FIRST, "loss") == [(1, 2.0), (2, 1.5)]
        assert view.metrics(run_id, FIRST, "lr") == [(1, 0.1)]

    def test_a_metric_name_may_hold_any_characters(
        self, tracker: Tracker, view: TrackerView, run_id: RunId
    ) -> None:
        stage = tracker.start_stage(stage_run_info(run_id))
        stage.log_metrics({"memory/max_active (GiB)": 3.5, "loss": 2.0}, step=1, time=T0)
        assert view.metrics(run_id, FIRST, "memory/max_active (GiB)") == [(1, 3.5)]
        assert view.metrics(run_id, FIRST, "loss") == [(1, 2.0)]

    def test_a_restarted_stage_continues_one_series(
        self, tracker: Tracker, view: TrackerView, run_id: RunId
    ) -> None:
        tracker.start_stage(stage_run_info(run_id)).log_metrics({"loss": 2.0}, step=1, time=T0)
        again = tracker.start_stage(stage_run_info(run_id, attempt="a2"))
        again.log_metrics({"loss": 1.0}, step=2, time=T0)
        assert view.metrics(run_id, FIRST, "loss") == [(1, 2.0), (2, 1.0)]

    def test_ending_a_stage_closes_its_run(
        self, tracker: Tracker, view: TrackerView, run_id: RunId
    ) -> None:
        stage = tracker.start_stage(stage_run_info(run_id))
        assert view.is_open(run_id, FIRST)
        stage.end(StageStatus.SUCCEEDED)
        assert not view.is_open(run_id, FIRST)

    def test_ending_the_run_closes_stages_still_open(
        self, tracker: Tracker, view: TrackerView, run_id: RunId
    ) -> None:
        tracker.start_stage(stage_run_info(run_id)).end(StageStatus.SUCCEEDED)
        tracker.start_stage(stage_run_info(run_id, SECOND))
        tracker.end_run(run_id, RunOutcome.FAILED)
        assert not view.is_open(run_id, FIRST)
        assert not view.is_open(run_id, SECOND)

    def test_ending_a_run_never_tracked_does_nothing(
        self, tracker: Tracker, view: TrackerView, run_id: RunId
    ) -> None:
        tracker.end_run(run_id, RunOutcome.SUCCEEDED)
        assert not view.is_open(run_id, FIRST)
