from decimal import Decimal

import pytest
from pydantic import ValidationError

from distillery.core.api import (
    ChatMessage,
    GenerationRequest,
    GenerationResult,
    Role,
    TeacherClient,
    TeacherRejectedError,
)
from distillery.core.testing import ECHO_MODEL, REPLY_COST, EchoTeacher
from distillery.core.testing.contracts import TeacherClientContract

SCRIPTED = "scripted/model"


class TestEchoTeacher(TeacherClientContract):
    @pytest.fixture(params=[False, True], ids=["echoing", "scripted"])
    def teacher(self, request: pytest.FixtureRequest) -> TeacherClient:
        return EchoTeacher({(SCRIPTED, "hi"): "hello"} if request.param else None)

    @pytest.fixture
    def model(self) -> str:
        return ECHO_MODEL


def _ask(model: str, content: str) -> GenerationRequest:
    return GenerationRequest(
        model=model,
        messages=(ChatMessage(role=Role.USER, content=content),),
        max_tokens=64,
        reasoning_tokens=8,
        temperature=0,
    )


def test_a_request_must_leave_tokens_to_answer_after_reasoning() -> None:
    with pytest.raises(ValidationError, match="fewer than max_tokens"):
        GenerationRequest(
            model=ECHO_MODEL,
            messages=(ChatMessage(role=Role.USER, content="hi"),),
            max_tokens=8,
            reasoning_tokens=8,
            temperature=0,
        )


def test_answers_with_scripted_replies_and_keeps_the_requests() -> None:
    cut_short = GenerationResult(
        text="", reasoning="", truncated=True, input_tokens=1, output_tokens=64, cost=Decimal(1)
    )
    teacher = EchoTeacher(
        {
            (SCRIPTED, "text"): "an answer",
            (SCRIPTED, "result"): cut_short,
            (SCRIPTED, "error"): TeacherRejectedError("no credit"),
        }
    )
    answered = teacher.generate(_ask(SCRIPTED, "text"))
    assert (answered.text, answered.cost) == ("an answer", REPLY_COST)
    assert teacher.generate(_ask(SCRIPTED, "result")) == cut_short
    with pytest.raises(TeacherRejectedError, match="no credit"):
        teacher.generate(_ask(SCRIPTED, "error"))
    assert [request.messages[-1].content for request in teacher.requests] == [
        "text",
        "result",
        "error",
    ]
