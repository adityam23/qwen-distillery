"""Tracks pipeline runs in MLflow (ADR-0018, ADR-0034).

A pipeline run is an MLflow run named after its run id, and each stage a nested run named after
the stage. Both are found again by their ``distillery.*`` tags, so a stage that restarts on a
new node reopens its run and continues its metric series. The stage's params are logged once,
flattened to dotted keys. MLflow refuses a whole batch for one metric name it does not
accept, so each name is first made one it accepts (``metric_key``).

Two stages that start at once may both create the pipeline's run. Each then keeps the oldest
and deletes its own, so they converge on one.
"""

import json
import re
from collections.abc import Iterator, Mapping
from datetime import datetime
from itertools import batched
from typing import Final

from pydantic import JsonValue

from distillery.core.api import RunId, RunOutcome, StageRunInfo, StageStatus
from distillery.core.api.clock import system_clock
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
_NOT_IN_METRIC_KEY: Final = re.compile(r"[^\w./\- :]")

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
            run_id = found[0].info.run_id
            self._api.update_run(run_id, RunStatus.RUNNING)
            self._api.log_batch(run_id, tags={ATTEMPT_TAG: info.attempt_id})
            return MlflowStageRun(self._api, run_id)
        run_id = self._api.create_run(experiment_id, info.stage, _now_ms(), tags)
        for batch in batched(flatten(info.params), _MAX_PARAMS_PER_BATCH):
            self._api.log_batch(run_id, params=dict(batch))
        return MlflowStageRun(self._api, run_id)

    def end_run(self, run_id: RunId, outcome: RunOutcome) -> None:
        status, end = _RUN_STATUS[outcome], _now_ms()
        for run in self._api.search_runs(self._experiment_id_once(), {RUN_ID_TAG: run_id}):
            if run.info.status is RunStatus.RUNNING or run.tag(LEVEL_TAG) == _PIPELINE:
                self._api.update_run(run.info.run_id, status, end)

    def _experiment_id_once(self) -> str:
        if self._experiment_id is None:
            self._experiment_id = self._api.experiment_id(self._experiment)
        return self._experiment_id

    def _pipeline_run(self, experiment_id: str, run_id: RunId) -> str:
        tags = {RUN_ID_TAG: run_id, LEVEL_TAG: _PIPELINE}
        if found := self._api.search_runs(experiment_id, tags):
            return found[0].info.run_id
        mine = self._api.create_run(experiment_id, run_id, _now_ms(), tags)
        oldest = self._api.search_runs(experiment_id, tags)[0].info.run_id
        if oldest != mine:
            self._api.delete_run(mine)
        return oldest


class MlflowStageRun:
    def __init__(self, api: MlflowApi, run_id: str) -> None:
        self._api = api
        self.run_id = run_id

    def log_metrics(self, metrics: Mapping[str, float], *, step: int, time: datetime) -> None:
        timestamp = _ms(time)
        entries = (
            {"key": metric_key(k), "value": v, "timestamp": timestamp, "step": step}
            for k, v in metrics.items()
        )
        for batch in batched(entries, _MAX_METRICS_PER_BATCH):
            self._api.log_batch(self.run_id, metrics=list(batch))

    def end(self, status: StageStatus) -> None:
        self._api.update_run(self.run_id, _stage_run_status(status), _now_ms())


def metric_key(name: str) -> str:
    """``name`` as MLflow accepts a metric name: each character other than a letter, a digit,
    ``_``, ``-``, ``.``, a space, ``:`` or ``/`` becomes ``_``."""
    return _NOT_IN_METRIC_KEY.sub("_", name)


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


def _now_ms() -> int:
    return _ms(system_clock())


def _ms(time: datetime) -> int:
    """``time`` as MLflow timestamps it: milliseconds since the epoch."""
    return int(time.timestamp() * 1000)
