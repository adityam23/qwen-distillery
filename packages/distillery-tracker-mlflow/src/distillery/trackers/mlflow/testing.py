"""An in-process stand-in for the parts of MLflow's REST API the tracker uses."""

import itertools
import json
import re
from typing import Any, Final

import httpx

from distillery.trackers.mlflow.rest import MlflowApi
from distillery.trackers.mlflow.settings import MlflowSettings
from distillery.trackers.mlflow.tracker import MlflowTracker

_URL: Final = "https://mlflow.test"
_PREFIX: Final = "/api/2.0/mlflow"
_CONDITION: Final = re.compile(r"tags\.`([^`]+)` = '((?:[^'\\]|\\.)*)'")


class FakeMlflow:
    """Experiments by name, and runs by id with their status, tags, params and metrics.

    Runs are dicts shaped like MLflow's ``Run``, except that ``data.tags`` and ``data.params``
    are plain dicts and ``data.metrics`` lists every logged entry. Set ``failure`` to answer
    every request with that HTTP status.
    """

    def __init__(self) -> None:
        self.experiments: dict[str, str] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []
        self.failure: int | None = None
        self._ids = itertools.count(1)

    def tracker(self, experiment: str = "distillery") -> MlflowTracker:
        settings = MlflowSettings(url=_URL, experiment=experiment)
        client = httpx.Client(base_url=_URL, transport=httpx.MockTransport(self.handle))
        return MlflowTracker(settings, MlflowApi(client))

    def runs_tagged(self, **tags: str) -> list[dict[str, Any]]:
        return [r for r in self.runs.values() if _matches(r, tags)]

    def handle(self, request: httpx.Request) -> httpx.Response:
        if self.failure is not None:
            return httpx.Response(self.failure, json={"error_code": "INTERNAL_ERROR"})
        path = request.url.path.removeprefix(_PREFIX)
        handler = getattr(self, "_" + path.strip("/").replace("/", "_").replace("-", "_"))
        return handler(request)

    def _experiments_get_by_name(self, request: httpx.Request) -> httpx.Response:
        name = request.url.params["experiment_name"]
        if name not in self.experiments:
            return _error(404, "RESOURCE_DOES_NOT_EXIST")
        return httpx.Response(200, json={"experiment": {"experiment_id": self.experiments[name]}})

    def _experiments_create(self, request: httpx.Request) -> httpx.Response:
        body = _body(request)
        if body["name"] in self.experiments:
            return _error(400, "RESOURCE_ALREADY_EXISTS")
        self.experiments[body["name"]] = str(next(self._ids))
        return httpx.Response(200, json={"experiment_id": self.experiments[body["name"]]})

    def _runs_search(self, request: httpx.Request) -> httpx.Response:
        body = _body(request)
        tags = {k: v.replace("\\'", "'") for k, v in _CONDITION.findall(body["filter"])}
        found = [
            r
            for r in sorted(self.runs.values(), key=lambda r: r["info"]["start_time"])
            if r["info"]["experiment_id"] in body["experiment_ids"] and _matches(r, tags)
        ]
        return httpx.Response(200, json={"runs": [_wire(r) for r in found]} if found else {})

    def _runs_create(self, request: httpx.Request) -> httpx.Response:
        body = _body(request)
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
        body = _body(request)
        self.deleted.append(body["run_id"])
        del self.runs[body["run_id"]]
        return httpx.Response(200, json={})

    def _runs_update(self, request: httpx.Request) -> httpx.Response:
        body = _body(request)
        info = self.runs[body["run_id"]]["info"]
        info["status"] = body["status"]
        if "end_time" in body:
            info["end_time"] = body["end_time"]
        return httpx.Response(200, json={"run_info": info})

    def _runs_log_batch(self, request: httpx.Request) -> httpx.Response:
        body = _body(request)
        data = self.runs[body["run_id"]]["data"]
        for param in body["params"]:
            if data["params"].get(param["key"], param["value"]) != param["value"]:
                return _error(400, "INVALID_PARAMETER_VALUE")
            data["params"][param["key"]] = param["value"]
        data["tags"].update({t["key"]: t["value"] for t in body["tags"]})
        data["metrics"].extend(body["metrics"])
        return httpx.Response(200, json={})


def _body(request: httpx.Request) -> dict[str, Any]:
    return json.loads(request.content)


def _matches(run: dict[str, Any], tags: dict[str, str]) -> bool:
    return all(run["data"]["tags"].get(k) == v for k, v in tags.items())


def _wire(run: dict[str, Any]) -> dict[str, Any]:
    """``run`` as MLflow sends it: tags as key-value pairs."""
    tags = [{"key": k, "value": v} for k, v in run["data"]["tags"].items()]
    return {"info": run["info"], "data": {"tags": tags}}


def _error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error_code": code, "message": code.lower()})
