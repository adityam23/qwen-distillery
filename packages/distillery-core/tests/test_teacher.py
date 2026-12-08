import pytest
from pydantic import ValidationError

from distillery.core.api import ChatMessage, GenerationRequest, Role, TeacherClient
from distillery.core.testing import ECHO_MODEL, EchoTeacher
from distillery.core.testing.contracts import TeacherClientContract


class TestEchoTeacher(TeacherClientContract):
    @pytest.fixture
    def teacher(self) -> TeacherClient:
        return EchoTeacher()

    @pytest.fixture
    def model(self) -> str:
        return ECHO_MODEL


def test_a_request_must_leave_tokens_to_answer_after_reasoning() -> None:
    with pytest.raises(ValidationError, match="fewer than max_tokens"):
        GenerationRequest(
            model=ECHO_MODEL,
            messages=(ChatMessage(role=Role.USER, content="hi"),),
            max_tokens=8,
            reasoning_tokens=8,
            temperature=0,
        )
