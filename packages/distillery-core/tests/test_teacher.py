from decimal import Decimal

import pytest
from pydantic import ValidationError

from distillery.core.api import (
    CachedTeacher,
    ChatMessage,
    ReasoningEffort,
    Role,
    TeacherClient,
    TeacherParams,
    TeacherRejectedError,
)
from distillery.core.api.teacher import RoutedTeacher
from distillery.core.testing import (
    ECHO_MODEL,
    REPLY_COST,
    EchoTeacher,
    InMemoryStore,
    cut_short,
    teacher_request,
)
from distillery.core.testing.contracts import TeacherClientContract

SCRIPTED = "scripted/model"


class TestEchoTeacher(TeacherClientContract):
    @pytest.fixture(params=[False, True], ids=["echoing", "scripted"])
    def teacher(self, request: pytest.FixtureRequest) -> TeacherClient:
        return EchoTeacher({(SCRIPTED, "hi"): "hello"} if request.param else None)

    @pytest.fixture
    def model(self) -> str:
        return ECHO_MODEL


class TestRoutedTeacher(TeacherClientContract):
    @pytest.fixture
    def teacher(self) -> TeacherClient:
        return RoutedTeacher({ECHO_MODEL: EchoTeacher()})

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


def test_answers_with_scripted_replies_and_keeps_the_requests() -> None:
    cut_short_result = cut_short(64, Decimal(1))
    teacher = EchoTeacher(
        {
            (SCRIPTED, "text"): "an answer",
            (SCRIPTED, "result"): cut_short_result,
            (SCRIPTED, "error"): TeacherRejectedError("no credit"),
        }
    )
    answered = teacher.generate(teacher_request(SCRIPTED, "text"))
    assert (answered.text, answered.cost) == ("an answer", REPLY_COST)
    assert teacher.generate(teacher_request(SCRIPTED, "result")) == cut_short_result
    with pytest.raises(TeacherRejectedError, match="no credit"):
        teacher.generate(teacher_request(SCRIPTED, "error"))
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
    paid = cached.generate(teacher_request(ECHO_MODEL, _TEN_WORDS, first))
    again = cached.generate(teacher_request(ECHO_MODEL, _TEN_WORDS, then))
    assert len(teacher.requests) == asked
    if asked == 1:
        assert again == paid.model_copy(update={"cost": Decimal(0)})


@pytest.mark.parametrize(("then", "asked"), [(8, 1), (6, 1), (9, 2)])
def test_a_completion_cut_short_is_kept_only_for_a_max_tokens_no_higher(
    then: int, asked: int
) -> None:
    teacher, cached, _ = _cached()
    assert cached.generate(teacher_request(ECHO_MODEL, _TEN_WORDS, 8)).truncated
    cached.generate(teacher_request(ECHO_MODEL, _TEN_WORDS, then))
    assert len(teacher.requests) == asked


def test_a_completion_asked_again_replaces_the_one_kept() -> None:
    teacher, cached, _ = _cached()
    cached.generate(teacher_request(ECHO_MODEL, _TEN_WORDS, 8))
    whole = cached.generate(teacher_request(ECHO_MODEL, _TEN_WORDS, 64))
    assert not whole.truncated
    assert cached.generate(teacher_request(ECHO_MODEL, _TEN_WORDS, 20)) == whole.model_copy(
        update={"cost": Decimal(0)}
    )
    assert len(teacher.requests) == 2


def test_each_sample_of_a_request_is_kept_apart() -> None:
    teacher, cached, _ = _cached()
    first = teacher_request(ECHO_MODEL, _TEN_WORDS)
    second = first.model_copy(update={"sample": 1})
    cached.generate(first)
    cached.generate(second)
    assert teacher.requests == [first, second]
    assert cached.generate(second).cost == 0
    assert len(teacher.requests) == 2


def test_other_requests_and_failures_are_not_answered_from_the_store() -> None:
    teacher, cached, store = _cached()
    cached.generate(teacher_request(ECHO_MODEL, _TEN_WORDS))
    cached.generate(teacher_request(ECHO_MODEL, "something else"))
    for _ in range(2):
        with pytest.raises(TeacherRejectedError):
            cached.generate(teacher_request(SCRIPTED, "error"))
    assert len(teacher.requests) == 4
    assert len(list(store.list("teacher/completions/"))) == 2


def _teacher_params(served: dict[str, list[str]], models: list[str]) -> TeacherParams:
    return TeacherParams.model_validate(
        {
            "teachers": {
                name: {"plugin": {"kind": "openai_compatible"}, "models": names}
                for name, names in served.items()
            },
            "models": {model: {"max_tokens": 64, "reasoning": "low"} for model in models},
        }
    )


def test_each_request_goes_to_the_teacher_that_serves_its_model() -> None:
    paid, free = EchoTeacher(), EchoTeacher({(SCRIPTED, "hi"): "hello"})
    routed = RoutedTeacher({ECHO_MODEL: paid, SCRIPTED: free})
    routed.generate(teacher_request(SCRIPTED, "hi"))
    routed.generate(teacher_request(ECHO_MODEL, "hi"))
    assert [r.model for r in paid.requests] == [ECHO_MODEL]
    assert [r.model for r in free.requests] == [SCRIPTED]


def test_teacher_params_ask_each_model_as_it_is_set_and_name_its_teacher() -> None:
    params = _teacher_params({"paid": [ECHO_MODEL], "free": [SCRIPTED]}, [ECHO_MODEL, SCRIPTED])
    message = ChatMessage(role=Role.USER, content="hi")
    request = params.request(SCRIPTED, [message], temperature=0.6, sample=2)
    assert (request.max_tokens, request.reasoning, request.sample) == (64, ReasoningEffort.LOW, 2)
    assert (params.teacher_of(SCRIPTED), params.teacher_of(ECHO_MODEL)) == ("free", "paid")


@pytest.mark.parametrize(
    "served",
    [{"paid": [ECHO_MODEL]}, {"paid": [ECHO_MODEL, SCRIPTED], "free": [SCRIPTED]}],
    ids=["unserved", "served-twice"],
)
def test_teachers_must_serve_each_model_exactly_once(served: dict[str, list[str]]) -> None:
    with pytest.raises(ValidationError, match="exactly once"):
        _teacher_params(served, [ECHO_MODEL, SCRIPTED])
