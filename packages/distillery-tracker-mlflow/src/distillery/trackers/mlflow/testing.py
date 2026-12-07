"""An in-process stand-in for the parts of MLflow's REST API the tracker uses, and a read of
what a tracker recorded there."""

import itertools
import re
from typing import Any, Final

import httpx

from distillery.core.api import RunId, StageName
from distillery.http.testing import FakeService, json_body
from distillery.trackers.mlflow.rest import MlflowApi, Run, RunStatus
from distillery.trackers.mlflow.settings import MlflowSettings
from distillery.trackers.mlflow.tracker import RUN_ID_TAG, STAGE_TAG, MlflowTracker, metric_key

_URL: Final = "https://mlflow.test"
_PREFIX: Final = "/api/2.0/mlflow"
_CONDITION: Final = re.compile(r"tags\.`([^`]+)` = '((?:[^'\\]|\\.)*)'")


class MlflowView:
    """What an ``MlflowTracker`` recorded in ``experiment``, read back over the REST API."""

    def __init__(self, api: MlflowApi, experiment: str = "distillery") -> None:
        self._api = api
        self._experiment = experiment

    def metrics(self, run_id: RunId, stage: StageName, key: str) -> list[tuple[int, float]]:
        """The series of the metric the tracker logged as ``key``."""
        run = self._stage_run(run_id, stage)
        history = () if run is None else self._api.metric_history(run.info.run_id, metric_key(key))
        return sorted((m.step, m.value) for m in history)

    def is_open(self, run_id: RunId, stage: StageName) -> bool:
        run = self._stage_run(run_id, stage)
        return run is not None and run.info.status is RunStatus.RUNNING

    def _stage_run(self, run_id: RunId, stage: StageName) -> Run | None:
        experiment_id = self._api.experiment_id(self._experiment)
        found = self._api.search_runs(experiment_id, {RUN_ID_TAG: run_id, STAGE_TAG: stage})
        return found[0] if found else None


class FakeMlflow(FakeService):
    """Experiments by name, and runs by id with their status, tags, params and metrics.

    Like MLflow, it refuses a whole batch that holds a metric name MLflow does not accept.
    Runs are dicts shaped like MLflow's ``Run``, except that ``data.tags`` and ``data.params``
    are plain dicts and ``data.metrics`` lists every logged entry.
    """

    url = _URL

    def __init__(self) -> None:
        super().__init__()
        self.experiments: dict[str, str] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []
        self._ids = itertools.count(1)

    def api(self) -> MlflowApi:
        return MlflowApi(self.client())

    def tracker(self, experiment: str = "distillery") -> MlflowTracker:
        return MlflowTracker(MlflowSettings(url=_URL, experiment=experiment), self.api())

    def runs_tagged(self, **tags: str) -> list[dict[str, Any]]:
        return [r for r in self.runs.values() if _matches(r, tags)]

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix(_PREFIX)
        handler = getattr(self, "_" + path.strip("/").replace("/", "_").replace("-", "_"))
        return handler(request)

    def failed(self, status: int) -> httpx.Response:
        return _error(status, "INTERNAL_ERROR")

    def _experiments_get_by_name(self, request: httpx.Request) -> httpx.Response:
        name = request.url.params["experiment_name"]
        if name not in self.experiments:
            return _error(404, "RESOURCE_DOES_NOT_EXIST")
        return httpx.Response(200, json={"experiment": {"experiment_id": self.experiments[name]}})

    def _experiments_create(self, request: httpx.Request) -> httpx.Response:
        body = json_body(request)
        if body["name"] in self.experiments:
            return _error(400, "RESOURCE_ALREADY_EXISTS")
        self.experiments[body["name"]] = str(next(self._ids))
        return httpx.Response(200, json={"experiment_id": self.experiments[body["name"]]})

    def _runs_search(self, request: httpx.Request) -> httpx.Response:
        body = json_body(request)
        tags = {k: v.replace("\\'", "'") for k, v in _CONDITION.findall(body["filter"])}
        found = [
            r
            for r in sorted(self.runs.values(), key=lambda r: r["info"]["start_time"])
            if r["info"]["experiment_id"] in body["experiment_ids"] and _matches(r, tags)
        ]
        return httpx.Response(200, json={"runs": [_wire(r) for r in found]} if found else {})

    def _runs_create(self, request: httpx.Request) -> httpx.Response:
        body = json_body(request)
        run_id = f"run{next(self._ids)}"
        self.runs[run_id] = {
            "info": {
                "run_id": run_id,
                "run_name": body["run_name"],
                "experiment_id": body["experiment_id"],
                "status": "RUNNING",
                "start_time": body["start_time"],
            },
            "data": {
                "tags": {t["key"]: t["value"] for t in body["tags"]},
                "params": {},
                "metrics": [],
            },
        }
        return httpx.Response(200, json={"run": _wire(self.runs[run_id])})

    def _runs_delete(self, request: httpx.Request) -> httpx.Response:
        body = json_body(request)
        self.deleted.append(body["run_id"])
        del self.runs[body["run_id"]]
        return httpx.Response(200, json={})

    def _runs_update(self, request: httpx.Request) -> httpx.Response:
        body = json_body(request)
        info = self.runs[body["run_id"]]["info"]
        info["status"] = body["status"]
        if "end_time" in body:
            info["end_time"] = body["end_time"]
        return httpx.Response(200, json={"run_info": info})

    def _runs_log_batch(self, request: httpx.Request) -> httpx.Response:
        body = json_body(request)
        data = self.runs[body["run_id"]]["data"]
        for param in body["params"]:
            if data["params"].get(param["key"], param["value"]) != param["value"]:
                return _error(400, "INVALID_PARAMETER_VALUE")
            data["params"][param["key"]] = param["value"]
        if any(metric_key(m["key"]) != m["key"] for m in body["metrics"]):
            return _error(400, "INVALID_PARAMETER_VALUE")
        data["tags"].update({t["key"]: t["value"] for t in body["tags"]})
        data["metrics"].extend(body["metrics"])
        return httpx.Response(200, json={})

    def _metrics_get_history(self, request: httpx.Request) -> httpx.Response:
        params = request.url.params
        logged = self.runs[params["run_id"]]["data"]["metrics"]
        history = [m for m in logged if m["key"] == params["metric_key"]]
        return httpx.Response(200, json={"metrics": history} if history else {})


def _matches(run: dict[str, Any], tags: dict[str, str]) -> bool:
    return all(run["data"]["tags"].get(k) == v for k, v in tags.items())


def _wire(run: dict[str, Any]) -> dict[str, Any]:
    """``run`` as MLflow sends it: tags as key-value pairs."""
    tags = [{"key": k, "value": v} for k, v in run["data"]["tags"].items()]
    return {"info": run["info"], "data": {"tags": tags}}


def _error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error_code": code, "message": code.lower()})
