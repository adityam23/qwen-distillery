"""The TeacherClient contract against live endpoints (ADR-0013, ADR-0064).

OpenRouter costs a few hundredths of a cent per run on ``openai/gpt-oss-120b``; the free tiers
cost nothing. Each key comes from the local ``keyring`` provider, and an endpoint whose key is
missing is skipped.
"""

from typing import Final

import pytest

from distillery.core.api import TeacherClient
from distillery.core.testing.contracts import TeacherClientContract
from distillery.core.testing.services import local_secret
from distillery.teachers.openai_compatible import PLUGIN

pytestmark = pytest.mark.integration

ENDPOINTS: Final[dict[str, tuple[str, dict[str, str], str]]] = {
    "openrouter": ("OPENROUTER_API_KEY", {}, "openai/gpt-oss-120b"),
    "openrouter-free": ("OPENROUTER_FREE_API_KEY", {}, "z-ai/glm-5.3:free"),
    "nvidia": (
        "NVIDIA_API_KEY",
        {"api": "openai", "base_url": "https://integrate.api.nvidia.com/v1"},
        "meta/llama-3.3-70b-instruct",
    ),
}
"""Each endpoint: the key's name, its settings besides the key, and a model it serves."""


@pytest.fixture(scope="module", params=sorted(ENDPOINTS))
def endpoint(request: pytest.FixtureRequest) -> tuple[TeacherClient, str]:
    key, settings, model = ENDPOINTS[request.param]
    teacher = PLUGIN.build({"api_key": local_secret(key).get_secret_value(), **settings})
    return teacher, model


class TestLiveEndpoints(TeacherClientContract):
    @pytest.fixture
    def teacher(self, endpoint: tuple[TeacherClient, str]) -> TeacherClient:
        return endpoint[0]

    @pytest.fixture
    def model(self, endpoint: tuple[TeacherClient, str]) -> str:
        return endpoint[1]
