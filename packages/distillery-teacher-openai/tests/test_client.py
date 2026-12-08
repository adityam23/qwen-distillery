from decimal import Decimal

import httpx
import pytest

from distillery.core.api import (
    ChatMessage,
    GenerationRequest,
    PluginGroup,
    Role,
    TeacherClient,
    TeacherError,
    TeacherRejectedError,
)
from distillery.core.testing import ECHO_MODEL, EchoTeacher, check_entry_point
from distillery.core.testing.contracts import TeacherClientContract
from distillery.teachers.openai_compatible import PLUGIN
from distillery.teachers.openai_compatible.client import MAX_BACKOFF_SECONDS
from distillery.teachers.openai_compatible.testing import (
    FakeOpenRouter,
    completion,
    error_reply,
)

REQUEST = GenerationRequest(
    model=ECHO_MODEL,
    messages=(
        ChatMessage(role=Role.SYSTEM, content="Be brief."),
        ChatMessage(role=Role.USER, content="hello there"),
    ),
    max_tokens=64,
    reasoning_tokens=16,
    temperature=0.6,
)


@pytest.fixture
def openrouter() -> FakeOpenRouter:
    return FakeOpenRouter(EchoTeacher())


class TestOpenRouterContract(TeacherClientContract):
    @pytest.fixture
    def teacher(self, openrouter: FakeOpenRouter) -> TeacherClient:
        return openrouter.teacher()

    @pytest.fixture
    def model(self) -> str:
        return ECHO_MODEL


def test_the_entry_point_builds_the_teacher() -> None:
    check_entry_point(PluginGroup.TEACHERS, "openai_compatible", PLUGIN, {"api_key": "sk-test"})


def test_a_request_asks_for_capped_reasoning(openrouter: FakeOpenRouter) -> None:
    openrouter.teacher().generate(REQUEST)
    assert openrouter.requests == [
        {
            "model": ECHO_MODEL,
            "messages": [
                {"role": "system", "content": "Be brief."},
                {"role": "user", "content": "hello there"},
            ],
            "max_tokens": 64,
            "reasoning": {"max_tokens": 16},
            "temperature": 0.6,
        }
    ]


def test_the_answer_its_reasoning_and_the_reported_cost_are_read(
    openrouter: FakeOpenRouter,
) -> None:
    openrouter.queued.append(completion(None, "length", completion_tokens=64, cost=0.00002))
    result = openrouter.teacher().generate(REQUEST)
    assert (result.text, result.reasoning, result.truncated) == ("", "thought", True)
    assert (result.output_tokens, result.cost) == (64, Decimal("0.00002"))


@pytest.mark.parametrize(
    "failure",
    [
        error_reply(429, "rate limited"),
        error_reply(502, "upstream failed"),
        httpx.Response(200, text="not json"),
        completion("partial", "error"),
    ],
    ids=["rate-limit", "provider", "unreadable", "failed-midway"],
)
def test_failures_a_retry_may_get_past_are_retried_after_growing_waits(
    openrouter: FakeOpenRouter, failure: httpx.Response
) -> None:
    openrouter.queued.extend([failure] * 3)
    result = openrouter.teacher(backoff_seconds=1).generate(REQUEST)
    assert result.text == "hello there"
    assert len(openrouter.requests) == 4
    assert all(0 <= wait <= limit for wait, limit in zip(openrouter.slept, (1, 2, 4), strict=True))


def test_waits_never_exceed_the_cap(openrouter: FakeOpenRouter) -> None:
    openrouter.queued.extend([error_reply(503, "busy")] * 9)
    openrouter.teacher(attempts=10, backoff_seconds=30).generate(REQUEST)
    assert max(openrouter.slept) <= MAX_BACKOFF_SECONDS


def test_a_failure_still_there_after_every_attempt_raises(openrouter: FakeOpenRouter) -> None:
    openrouter.failure = 503
    with pytest.raises(TeacherError, match="503 busy"):
        openrouter.teacher(attempts=3).generate(REQUEST)
    assert len(openrouter.requests) == 0
    assert len(openrouter.slept) == 2


@pytest.mark.parametrize("status", [401, 402, 404])
def test_failures_only_the_user_can_fix_are_rejected_at_once(
    openrouter: FakeOpenRouter, status: int
) -> None:
    openrouter.queued.append(error_reply(status, "no"))
    with pytest.raises(TeacherRejectedError, match=f"{status} no"):
        openrouter.teacher().generate(REQUEST)
    assert openrouter.slept == []


def test_a_request_the_provider_refuses_fails_without_a_retry(
    openrouter: FakeOpenRouter,
) -> None:
    openrouter.queued.append(error_reply(400, "context too long"))
    with pytest.raises(TeacherError, match="400 context too long") as raised:
        openrouter.teacher().generate(REQUEST)
    assert not isinstance(raised.value, TeacherRejectedError)
    assert openrouter.slept == []


def test_an_endpoint_that_does_not_report_costs_is_rejected(openrouter: FakeOpenRouter) -> None:
    openrouter.queued.append(completion("hi", cost=None))
    with pytest.raises(TeacherRejectedError, match="does not report the cost"):
        openrouter.teacher().generate(REQUEST)
