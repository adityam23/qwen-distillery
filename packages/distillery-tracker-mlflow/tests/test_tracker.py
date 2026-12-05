import json

import httpx
import pytest
from pydantic import JsonValue

from distillery.core.api import (
    PluginGroup,
    RunOutcome,
    StageName,
    StageRunInfo,
    StageStatus,
    Tracker,
)
from distillery.core.plugins import load_plugin
from distillery.core.testing import FIRST, RUN_ID, SECOND, T0, stage_run_info
from distillery.core.testing.contracts import TrackerContract, TrackerView
from distillery.trackers.mlflow import PLUGIN, MlflowError, MlflowTracker
from distillery.trackers.mlflow.testing import FakeMlflow, MlflowView
from distillery.trackers.mlflow.tracker import flatten

RUN = RUN_ID


def _info(stage: StageName = FIRST, attempt: str = "a1") -> StageRunInfo:
    params: dict[str, JsonValue] = {
        "steps": 3,
        "schedule": {"warmup": 0.1, "kind": "wsd"},
        "note": "it's",
    }
    return stage_run_info(RUN, stage, attempt, params)


@pytest.fixture
def mlflow() -> FakeMlflow:
    return FakeMlflow()


class TestMlflowContract(TrackerContract):
    @pytest.fixture
    def tracker(self, mlflow: FakeMlflow) -> Tracker:
        return mlflow.tracker()

    @pytest.fixture
    def view(self, mlflow: FakeMlflow) -> TrackerView:
        return MlflowView(mlflow.api())


def test_a_stage_run_nests_under_its_pipeline_run(mlflow: FakeMlflow) -> None:
    tracker = mlflow.tracker()
    stage = tracker.start_stage(_info())
    stage.log_metrics({"loss": 0.5, "decay": 0.0}, step=2, time=T0)
    stage.end(StageStatus.SUCCEEDED)

    [pipeline] = mlflow.runs_tagged(**{"distillery.level": "pipeline"})
    [run] = mlflow.runs_tagged(**{"distillery.level": "stage"})
    assert mlflow.experiments == {"distillery": "1"}
    assert pipeline["info"]["run_name"] == RUN
    assert run["info"]["run_name"] == "first"
    assert run["info"]["status"] == "FINISHED"
    assert {
        k: run["data"]["tags"][k]
        for k in ("distillery.run_id", "distillery.stage", "distillery.attempt_id")
    } == {"distillery.run_id": RUN, "distillery.stage": "first", "distillery.attempt_id": "a1"}
    assert run["data"]["tags"]["mlflow.parentRunId"] == pipeline["info"]["run_id"]
    assert run["data"]["params"] == {
        "steps": "3",
        "schedule.warmup": "0.1",
        "schedule.kind": "wsd",
        "note": "it's",
    }
    assert run["data"]["metrics"] == [
        {"key": "loss", "value": 0.5, "timestamp": int(T0.timestamp() * 1000), "step": 2},
        {"key": "decay", "value": 0.0, "timestamp": int(T0.timestamp() * 1000), "step": 2},
    ]


def test_a_restarted_stage_continues_its_run(mlflow: FakeMlflow) -> None:
    first = mlflow.tracker().start_stage(_info())
    first.log_metrics({"loss": 1.0}, step=1, time=T0)
    again = mlflow.tracker().start_stage(_info(attempt="a2"))
    again.log_metrics({"loss": 0.5}, step=2, time=T0)
    second = mlflow.tracker().start_stage(_info(SECOND))

    assert len(mlflow.runs_tagged(**{"distillery.level": "pipeline"})) == 1
    [run] = mlflow.runs_tagged(**{"distillery.stage": "first"})
    assert again.run_id == first.run_id != second.run_id
    assert run["info"]["status"] == "RUNNING"
    assert run["data"]["tags"]["distillery.attempt_id"] == "a2"
    assert [m["step"] for m in run["data"]["metrics"]] == [1, 2]


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (StageStatus.SUCCEEDED, "FINISHED"),
        (StageStatus.FAILED, "FAILED"),
        (StageStatus.STOPPED_USER, "KILLED"),
        (StageStatus.STOPPED_BUDGET, "KILLED"),
    ],
)
def test_a_stage_run_ends_as_its_attempt(
    mlflow: FakeMlflow, status: StageStatus, expected: str
) -> None:
    mlflow.tracker().start_stage(_info()).end(status)
    [run] = mlflow.runs_tagged(**{"distillery.stage": "first"})
    assert run["info"]["status"] == expected
    assert "end_time" in run["info"]


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (RunOutcome.SUCCEEDED, "FINISHED"),
        (RunOutcome.FAILED, "FAILED"),
        (RunOutcome.STOPPED, "KILLED"),
    ],
)
def test_ending_a_run_closes_it_and_its_open_stage_runs(
    mlflow: FakeMlflow, outcome: RunOutcome, expected: str
) -> None:
    tracker = mlflow.tracker()
    tracker.start_stage(_info()).end(StageStatus.SUCCEEDED)
    tracker.start_stage(_info(SECOND))  # its node was lost for good
    tracker.end_run(RUN, outcome)

    statuses = {r["info"]["run_name"]: r["info"]["status"] for r in mlflow.runs.values()}
    assert statuses == {RUN: expected, "first": "FINISHED", "second": expected}


class _RacingMlflow(FakeMlflow):
    """Another node creates the pipeline run just after this one looked for it."""

    def _runs_create(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        tags = {t["key"]: t["value"] for t in body["tags"]}
        if tags.get("distillery.level") == "pipeline" and not self.runs:
            earlier = body | {"start_time": body["start_time"] - 1}
            super()._runs_create(httpx.Request("POST", request.url, json=earlier))
        return super()._runs_create(request)


def test_racing_nodes_converge_on_one_pipeline_run() -> None:
    mlflow = _RacingMlflow()
    stage = mlflow.tracker().start_stage(_info())

    [pipeline] = mlflow.runs_tagged(**{"distillery.level": "pipeline"})
    assert mlflow.deleted == ["run3"]
    assert pipeline["info"]["run_id"] == "run2"
    assert mlflow.runs[stage.run_id]["data"]["tags"]["mlflow.parentRunId"] == "run2"


def test_an_existing_experiment_is_reused(mlflow: FakeMlflow) -> None:
    mlflow.experiments["lab"] = "7"
    mlflow.tracker("lab").start_stage(_info())
    assert {r["info"]["experiment_id"] for r in mlflow.runs.values()} == {"7"}


def test_mlflow_errors_carry_the_error_code(mlflow: FakeMlflow) -> None:
    mlflow.failure = 503
    with pytest.raises(MlflowError) as error:
        mlflow.tracker().start_stage(_info())
    assert error.value.code == "INTERNAL_ERROR"
    assert "503" in str(error.value)


def test_params_are_flattened_and_truncated() -> None:
    assert dict(flatten({"a": {"b": [1, 2], "c": None}, "long": "x" * 7000})) == {
        "a.b": "[1, 2]",
        "a.c": "null",
        "long": "x" * 6000,
    }


def test_the_mlflow_entry_point_builds_a_tracker() -> None:
    plugin = load_plugin(PluginGroup.TRACKERS, "mlflow")
    assert plugin is PLUGIN
    tracker = plugin.build({"url": "http://mlflow.test:5000", "proxy_url": "http://localhost:1055"})
    assert isinstance(tracker, MlflowTracker)
