"""Tracks pipeline runs in MLflow (ADR-0018).

A pipeline run is an MLflow run named after its run id, and each stage a nested run named after
the stage. Both are found again by their ``distillery.*`` tags, so a stage that restarts on a
new node reopens its run and continues its metric series. The stage's params are logged once,
flattened to dotted keys.

Two stages that start at once may both create the pipeline's run. Each then keeps the oldest
and deletes its own, so they converge on one.
"""

import json
from collections.abc import Iterator, Mapping
from datetime import datetime
from time import time_ns
from typing import Any, Final

from pydantic import JsonValue

from distillery.core.api import RunId, RunOutcome, StageRunInfo, StageStatus
from distillery.trackers.mlflow.rest import MlflowApi, RunStatus
from distillery.trackers.mlflow.settings import MlflowSettings

RUN_ID_TAG: Final = "distillery.run_id"
LEVEL_TAG: Final = "distillery.level"
STAGE_TAG: Final = "distillery.stage"
ATTEMPT_TAG: Final = "distillery.attempt_id"
PARENT_TAG: Final = "mlflow.parentRunId"

_PIPELINE: Final = "pipeline"
_STAGE: Final = "stage"
_MAX_PARAM_LENGTH: Final = 6000
_MAX_PARAMS_PER_BATCH: Final = 100
_MAX_METRICS_PER_BATCH: Final = 1000

_RUN_STATUS: Final = {
    RunOutcome.SUCCEEDED: RunStatus.FINISHED,
    RunOutcome.FAILED: RunStatus.FAILED,
    RunOutcome.STOPPED: RunStatus.KILLED,
}


class MlflowTracker:
    def __init__(self, settings: MlflowSettings, api: MlflowApi | None = None) -> None:
        self._experiment = settings.experiment
        self._api = api or MlflowApi.connect(settings)
        self._experiment_id: str | None = None

    def start_stage(self, info: StageRunInfo) -> "MlflowStageRun":
        experiment_id = self._experiment_id_once()
        parent = self._pipeline_run(experiment_id, info.run_id)
        tags = {
            RUN_ID_TAG: info.run_id,
            LEVEL_TAG: _STAGE,
            STAGE_TAG: info.stage,
            ATTEMPT_TAG: info.attempt_id,
            "distillery.kind": info.kind.value,
            "distillery.stage_key": info.stage_key,
            "distillery.image": info.image,
            PARENT_TAG: parent,
        }
        found = self._api.search_runs(
            experiment_id, {RUN_ID_TAG: info.run_id, STAGE_TAG: info.stage}
        )
        if found:
            run_id = found[0]["info"]["run_id"]
            self._api.update_run(run_id, RunStatus.RUNNING)
            self._api.log_batch(run_id, tags={ATTEMPT_TAG: info.attempt_id})
            return MlflowStageRun(self._api, run_id)
        run_id = self._api.create_run(experiment_id, info.stage, _now_ms(), tags)
        params = dict(flatten(info.params))
        keys = list(params)
        for start in range(0, len(keys), _MAX_PARAMS_PER_BATCH):
            batch = {k: params[k] for k in keys[start : start + _MAX_PARAMS_PER_BATCH]}
            self._api.log_batch(run_id, params=batch)
        return MlflowStageRun(self._api, run_id)

    def end_run(self, run_id: RunId, outcome: RunOutcome) -> None:
        status, end = _RUN_STATUS[outcome], _now_ms()
        for run in self._api.search_runs(self._experiment_id_once(), {RUN_ID_TAG: run_id}):
            info = run["info"]
            if info["status"] == RunStatus.RUNNING or _level(run) == _PIPELINE:
                self._api.update_run(info["run_id"], status, end)

    def _experiment_id_once(self) -> str:
        if self._experiment_id is None:
            self._experiment_id = self._api.experiment_id(self._experiment)
        return self._experiment_id

    def _pipeline_run(self, experiment_id: str, run_id: RunId) -> str:
        tags = {RUN_ID_TAG: run_id, LEVEL_TAG: _PIPELINE}
        if found := self._api.search_runs(experiment_id, tags):
            return found[0]["info"]["run_id"]
        mine = self._api.create_run(experiment_id, run_id, _now_ms(), tags)
        oldest = self._api.search_runs(experiment_id, tags)[0]["info"]["run_id"]
        if oldest != mine:
            self._api.delete_run(mine)
        return oldest


class MlflowStageRun:
    def __init__(self, api: MlflowApi, run_id: str) -> None:
        self._api = api
        self.run_id = run_id

    def log_metrics(self, metrics: Mapping[str, float], *, step: int, time: datetime) -> None:
        timestamp = int(time.timestamp() * 1000)
        entries = [
            {"key": k, "value": v, "timestamp": timestamp, "step": step} for k, v in metrics.items()
        ]
        for start in range(0, len(entries), _MAX_METRICS_PER_BATCH):
            self._api.log_batch(
                self.run_id, metrics=entries[start : start + _MAX_METRICS_PER_BATCH]
            )

    def end(self, status: StageStatus) -> None:
        self._api.update_run(self.run_id, _stage_run_status(status), _now_ms())


def flatten(params: Mapping[str, JsonValue], prefix: str = "") -> Iterator[tuple[str, str]]:
    """``params`` as MLflow params: nested keys joined with dots, values as text."""
    for key, value in params.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            yield from flatten(value, f"{name}.")
        else:
            text = value if isinstance(value, str) else json.dumps(value)
            yield name, text[:_MAX_PARAM_LENGTH]


def _stage_run_status(status: StageStatus) -> RunStatus:
    if status is StageStatus.SUCCEEDED:
        return RunStatus.FINISHED
    if status is StageStatus.FAILED:
        return RunStatus.FAILED
    return RunStatus.KILLED


def _level(run: Mapping[str, Any]) -> str | None:
    for tag in run.get("data", {}).get("tags", []):
        if tag["key"] == LEVEL_TAG:
            return tag["value"]
    return None


def _now_ms() -> int:
    return time_ns() // 1_000_000
