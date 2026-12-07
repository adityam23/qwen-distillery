"""The Backend contract against the real Runpod API (ADR-0031).

Costs a few minutes of the cheapest 1-GPU on-demand pod per provisioning test, and terminates every
pod it starts. The API key is ``secret://RUNPOD_API_KEY`` from the local ``keyring`` provider.
"""

from typing import cast

import pytest

from distillery.backends.runpod import PLUGIN
from distillery.core.api import (
    Backend,
    PluginGroup,
    ResourceRequirement,
    SecretError,
    SecretProvider,
    SecretRef,
)
from distillery.core.plugins import load_plugin
from distillery.core.testing import ONE_GPU
from distillery.core.testing.contracts import BackendContract

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def live_backend() -> Backend:
    secrets = cast(SecretProvider, load_plugin(PluginGroup.SECRETS, "keyring").build({}))
    try:
        key = secrets.get(SecretRef(name="RUNPOD_API_KEY"))
    except SecretError as error:
        pytest.skip(f"no Runpod API key: {error}")
    return PLUGIN.build({"api_key": key.get_secret_value()})


class TestRunpodLive(BackendContract):
    @pytest.fixture
    def backend(self, live_backend: Backend) -> Backend:
        return live_backend

    @pytest.fixture
    def requirement(self) -> ResourceRequirement:
        return ONE_GPU
