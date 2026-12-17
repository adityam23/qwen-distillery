from decimal import Decimal

import pytest
from pydantic import ValidationError

from distillery.core.api import (
    CachedTeacher,
    ChatMessage,
    GenerationRequest,
    GenerationResult,
    Role,
    TeacherClient,
    TeacherRejectedError,
)
from distillery.core.testing import ECHO_MODEL, REPLY_COST, EchoTeacher, InMemoryStore
from distillery.core.testing.contracts import TeacherClientContract

SCRIPTED = "scripted/model"


class TestEchoTeacher(TeacherClientContract):
    @pytest.fixture(params=[False, True], ids=["echoing", "scripted"])
    def teacher(self, request: pytest.FixtureRequest) -> TeacherClient:
        return EchoTeacher({(SCRIPTED, "hi"): "hello"} if request.param else None)

    @pytest.fixture
    def model(self) -> str:
        return ECHO_MODEL


class TestCachedTeacher(TeacherClientContract):
    @pytest.fixture
    def teacher(self) -> TeacherClient:
        return CachedTeacher(EchoTeacher(), InMemoryStore())

    @pytest.fixture
    def model(self) -> str:
        return ECHO_MODEL


def _ask(model: str, content: str, max_tokens: int = 64) -> GenerationRequest:
    return GenerationRequest(
        model=model,
        messages=(ChatMessage(role=Role.USER, content=content),),
        max_tokens=max_tokens,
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


_TEN_WORDS = " ".join(str(n) for n in range(10))


def _cached() -> tuple[EchoTeacher, CachedTeacher, InMemoryStore]:
    teacher = EchoTeacher({(SCRIPTED, "error"): TeacherRejectedError("no credit")})
    store = InMemoryStore()
    return teacher, CachedTeacher(teacher, store), store


@pytest.mark.parametrize(("first", "then", "asked"), [(64, 64, 1), (64, 10, 1), (64, 9, 2)])
def test_a_whole_completion_is_kept_for_any_max_tokens_it_fits_in(
    first: int, then: int, asked: int
) -> None:
    teacher, cached, _ = _cached()
    paid = cached.generate(_ask(ECHO_MODEL, _TEN_WORDS, first))
    again = cached.generate(_ask(ECHO_MODEL, _TEN_WORDS, then))
    assert len(teacher.requests) == asked
    if asked == 1:
        assert again == paid.model_copy(update={"cost": Decimal(0)})


@pytest.mark.parametrize(("then", "asked"), [(12, 1), (10, 1), (13, 2)])
def test_a_completion_cut_short_is_kept_only_for_a_max_tokens_no_higher(
    then: int, asked: int
) -> None:
    teacher, cached, _ = _cached()
    assert cached.generate(_ask(ECHO_MODEL, _TEN_WORDS, 12)).truncated
    cached.generate(_ask(ECHO_MODEL, _TEN_WORDS, then))
    assert len(teacher.requests) == asked


def test_a_completion_asked_again_replaces_the_one_kept() -> None:
    teacher, cached, _ = _cached()
    cached.generate(_ask(ECHO_MODEL, _TEN_WORDS, 12))
    whole = cached.generate(_ask(ECHO_MODEL, _TEN_WORDS, 64))
    assert not whole.truncated
    assert cached.generate(_ask(ECHO_MODEL, _TEN_WORDS, 20)) == whole.model_copy(
        update={"cost": Decimal(0)}
    )
    assert len(teacher.requests) == 2


def test_each_sample_of_a_request_is_kept_apart() -> None:
    teacher, cached, _ = _cached()
    first = _ask(ECHO_MODEL, _TEN_WORDS)
    second = first.model_copy(update={"sample": 1})
    cached.generate(first)
    cached.generate(second)
    assert teacher.requests == [first, second]
    assert cached.generate(second).cost == 0
    assert len(teacher.requests) == 2


def test_other_requests_and_failures_are_not_answered_from_the_store() -> None:
    teacher, cached, store = _cached()
    cached.generate(_ask(ECHO_MODEL, _TEN_WORDS))
    cached.generate(_ask(ECHO_MODEL, "something else"))
    for _ in range(2):
        with pytest.raises(TeacherRejectedError):
            cached.generate(_ask(SCRIPTED, "error"))
    assert len(teacher.requests) == 4
    assert len(list(store.list("teacher/completions/"))) == 2
