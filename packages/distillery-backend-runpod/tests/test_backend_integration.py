"""The Backend contract against the real Runpod API (ADR-0031).

Costs a few minutes of the cheapest 1-GPU on-demand pod per provisioning test, and terminates every
pod it starts. The API key is ``secret://RUNPOD_API_KEY`` from the local ``keyring`` provider.
"""

import pytest

from distillery.backends.runpod import PLUGIN
from distillery.core.api import Backend, ResourceRequirement
from distillery.core.testing import ONE_GPU
from distillery.core.testing.contracts import BackendContract
from distillery.core.testing.services import local_secret

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def live_backend() -> Backend:
    return PLUGIN.build({"api_key": local_secret("RUNPOD_API_KEY").get_secret_value()})


class TestRunpodLive(BackendContract):
    @pytest.fixture
    def backend(self, live_backend: Backend) -> Backend:
        return live_backend

    @pytest.fixture
    def requirement(self) -> ResourceRequirement:
        return ONE_GPU
