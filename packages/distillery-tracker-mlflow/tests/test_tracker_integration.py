"""MlflowTracker against a live MLflow server: ``DISTILLERY_MLFLOW_TEST_URL``, or a container."""

from collections.abc import Iterator

import httpx
import pytest

from distillery.core.api import Tracker
from distillery.core.testing.contracts import TrackerContract, TrackerView
from distillery.core.testing.services import Container, live_service
from distillery.trackers.mlflow import MlflowSettings, MlflowTracker
from distillery.trackers.mlflow.rest import MlflowApi
from distillery.trackers.mlflow.testing import MlflowView

pytestmark = pytest.mark.integration

MLFLOW = Container(
    "ghcr.io/mlflow/mlflow:v3.18.0",
    5000,
    command=("mlflow", "server", "--host", "0.0.0.0", "--port", "5000"),
)
EXPERIMENT = "distillery-contract"


def _healthy(url: str) -> None:
    httpx.get(f"{url}/health").raise_for_status()


@pytest.fixture(scope="module")
def settings() -> Iterator[MlflowSettings]:
    with live_service("DISTILLERY_MLFLOW_TEST_URL", MLFLOW, _healthy) as url:
        yield MlflowSettings(url=url, experiment=EXPERIMENT)


class TestMlflowLive(TrackerContract):
    @pytest.fixture
    def tracker(self, settings: MlflowSettings) -> Tracker:
        return MlflowTracker(settings)

    @pytest.fixture
    def view(self, settings: MlflowSettings) -> TrackerView:
        return MlflowView(MlflowApi.connect(settings), EXPERIMENT)
