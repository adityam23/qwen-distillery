"""The parts of MLflow's REST API (``/api/2.0/mlflow``) the tracker uses.

The REST API rather than the ``mlflow`` package keeps the node image light and sends the
tracker's requests through the node's tailnet proxy (``mesh_proxy``, ADR-0030).
"""

from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any, Final, Self, cast

import httpx
from pydantic import BaseModel, ValidationError

from distillery.core.api import mesh_proxy
from distillery.trackers.mlflow.settings import MlflowSettings

_PREFIX: Final = "/api/2.0/mlflow"
_MAX_RUNS: Final = 1000


class MlflowError(Exception):
    """MLflow refused a request. ``code`` is its ``error_code``, such as
    ``RESOURCE_DOES_NOT_EXIST``."""

    def __init__(self, message: str, code: str = "") -> None:
        super().__init__(message)
        self.code = code


class _Problem(BaseModel):
    error_code: str = ""
    message: str = ""


class RunStatus(StrEnum):
    RUNNING = "RUNNING"
    FINISHED = "FINISHED"
    FAILED = "FAILED"
    KILLED = "KILLED"


type Tags = Mapping[str, str]


class MlflowApi:
    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    @classmethod
    def connect(cls, settings: MlflowSettings) -> Self:
        return cls(
            httpx.Client(
                base_url=settings.url,
                proxy=mesh_proxy(),
                timeout=httpx.Timeout(settings.timeout_seconds),
            )
        )

    def experiment_id(self, name: str) -> str:
        """The id of the experiment ``name``, which is created if missing."""
        try:
            reply = self._call("GET", "/experiments/get-by-name", params={"experiment_name": name})
            return reply["experiment"]["experiment_id"]
        except MlflowError as error:
            if error.code != "RESOURCE_DOES_NOT_EXIST":
                raise
        try:
            return self._call("POST", "/experiments/create", json={"name": name})["experiment_id"]
        except MlflowError as error:
            if error.code != "RESOURCE_ALREADY_EXISTS":
                raise
        return self.experiment_id(name)

    def search_runs(self, experiment_id: str, tags: Tags) -> list[dict[str, Any]]:
        """The runs carrying every tag in ``tags``, oldest first."""
        condition = " AND ".join(f"tags.`{k}` = '{_quoted(v)}'" for k, v in tags.items())
        reply = self._call(
            "POST",
            "/runs/search",
            json={
                "experiment_ids": [experiment_id],
                "filter": condition,
                "max_results": _MAX_RUNS,
                "order_by": ["attributes.start_time ASC"],
            },
        )
        return list(reply.get("runs", []))

    def create_run(self, experiment_id: str, name: str, start_ms: int, tags: Tags) -> str:
        reply = self._call(
            "POST",
            "/runs/create",
            json={
                "experiment_id": experiment_id,
                "run_name": name,
                "start_time": start_ms,
                "tags": _pairs(tags),
            },
        )
        return reply["run"]["info"]["run_id"]

    def delete_run(self, run_id: str) -> None:
        self._call("POST", "/runs/delete", json={"run_id": run_id})

    def update_run(self, run_id: str, status: RunStatus, end_ms: int | None = None) -> None:
        body: dict[str, Any] = {"run_id": run_id, "status": status.value}
        if end_ms is not None:
            body["end_time"] = end_ms
        self._call("POST", "/runs/update", json=body)

    def log_batch(
        self,
        run_id: str,
        *,
        metrics: Sequence[Mapping[str, Any]] = (),
        params: Mapping[str, str] | None = None,
        tags: Tags | None = None,
    ) -> None:
        self._call(
            "POST",
            "/runs/log-batch",
            json={
                "run_id": run_id,
                "metrics": list(metrics),
                "params": _pairs(params or {}),
                "tags": _pairs(tags or {}),
            },
        )

    def metric_history(self, run_id: str, key: str) -> list[dict[str, Any]]:
        """Every value logged for ``key`` in the run, each with its step and timestamp."""
        reply = self._call(
            "GET", "/metrics/get-history", params={"run_id": run_id, "metric_key": key}
        )
        return list(reply.get("metrics", []))

    def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        response = self._client.request(method, _PREFIX + path, **kwargs)
        if response.is_error:
            try:
                problem = _Problem.model_validate_json(response.content)
            except ValidationError:
                problem = _Problem()
            detail = problem.message or response.text[:300]
            raise MlflowError(
                f"{method} {path}: {response.status_code} {detail}", problem.error_code
            )
        return cast(dict[str, Any], response.json()) if response.content else {}


def _pairs(values: Mapping[str, str]) -> list[dict[str, str]]:
    return [{"key": k, "value": v} for k, v in values.items()]


def _quoted(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")
