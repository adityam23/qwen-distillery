"""The TeacherClient contract against OpenRouter (ADR-0013).

Costs a few hundredths of a cent per run on ``openai/gpt-oss-120b``. The API key is
``secret://OPENROUTER_API_KEY`` from the local ``keyring`` provider.
"""

import pytest

from distillery.core.api import TeacherClient
from distillery.core.testing.contracts import TeacherClientContract
from distillery.core.testing.services import local_secret
from distillery.teachers.openai_compatible import PLUGIN

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def live_teacher() -> TeacherClient:
    return PLUGIN.build({"api_key": local_secret("OPENROUTER_API_KEY").get_secret_value()})


class TestOpenRouterLive(TeacherClientContract):
    @pytest.fixture
    def teacher(self, live_teacher: TeacherClient) -> TeacherClient:
        return live_teacher

    @pytest.fixture
    def model(self) -> str:
        return "openai/gpt-oss-120b"
