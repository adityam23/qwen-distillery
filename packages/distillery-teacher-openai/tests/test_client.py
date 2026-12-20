from collections.abc import Callable
from decimal import Decimal

import httpx
import pytest

from distillery.core.api import (
    ChatMessage,
    GenerationRequest,
    PluginGroup,
    ReasoningEffort,
    Role,
    TeacherClient,
    TeacherError,
    TeacherRejectedError,
)
from distillery.core.testing import ECHO_MODEL, EchoTeacher, check_entry_point
from distillery.core.testing.contracts import TeacherClientContract
from distillery.teachers.openai_compatible import PLUGIN
from distillery.teachers.openai_compatible.client import COST_LOOKUP_SECONDS, MAX_BACKOFF_SECONDS
from distillery.teachers.openai_compatible.testing import (
    GENERATION,
    PROVIDER,
    FakeOpenRouter,
    completion,
    dropped_midway,
    error_reply,
    failed_midway,
    not_found,
)

REQUEST = GenerationRequest(
    model=ECHO_MODEL,
    messages=(
        ChatMessage(role=Role.SYSTEM, content="Be brief."),
        ChatMessage(role=Role.USER, content="hello there"),
    ),
    max_tokens=64,
    reasoning=16,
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


@pytest.mark.parametrize(
    ("reasoning", "asked"),
    [(16, {"max_tokens": 16}), (ReasoningEffort.MEDIUM, {"effort": "medium"})],
    ids=["budget", "effort"],
)
def test_a_request_streams_with_its_reasoning_from_providers_that_take_every_parameter(
    openrouter: FakeOpenRouter, reasoning: int | ReasoningEffort, asked: dict[str, object]
) -> None:
    openrouter.teacher().generate(REQUEST.model_copy(update={"reasoning": reasoning}))
    assert openrouter.requests == [
        {
            "model": ECHO_MODEL,
            "messages": [
                {"role": "system", "content": "Be brief."},
                {"role": "user", "content": "hello there"},
            ],
            "max_tokens": 64,
            "reasoning": asked,
            "temperature": 0.6,
            "stream": True,
            "provider": {"require_parameters": True},
        }
    ]


def test_the_answer_its_reasoning_the_provider_and_the_reported_cost_are_read(
    openrouter: FakeOpenRouter,
) -> None:
    openrouter.queued.append(
        completion(None, "length", completion_tokens=64, reasoning_tokens=60, cost=0.00002)
    )
    result = openrouter.teacher().generate(REQUEST)
    assert (result.text, result.reasoning, result.truncated) == ("", "thought", True)
    assert (result.output_tokens, result.reasoning_tokens) == (64, 60)
    assert (result.provider, result.cost) == (PROVIDER, Decimal("0.00002"))


@pytest.mark.parametrize(
    "failure",
    [
        lambda: error_reply(429, "rate limited"),
        lambda: error_reply(502, "upstream failed"),
        lambda: httpx.Response(200, text="not json"),
        lambda: httpx.Response(200, text="data: {not json}\n\n"),
        lambda: failed_midway("upstream died"),
        dropped_midway,
    ],
    ids=["rate-limit", "provider", "not-a-stream", "unreadable", "failed-midway", "dropped"],
)
def test_failures_a_retry_may_get_past_are_retried_after_growing_waits(
    openrouter: FakeOpenRouter, failure: Callable[[], httpx.Response]
) -> None:
    openrouter.generations[GENERATION] = Decimal(0)
    openrouter.queued.extend(failure() for _ in range(3))
    result = openrouter.teacher(backoff_seconds=1).generate(REQUEST)
    assert result.text == "hello there"
    assert len(openrouter.requests) == 4
    assert all(0 <= wait <= limit for wait, limit in zip(openrouter.slept, (1, 2, 4), strict=True))


def test_what_attempts_cut_off_midway_cost_is_looked_up_after_the_retries_and_added(
    openrouter: FakeOpenRouter,
) -> None:
    openrouter.generations[GENERATION] = Decimal("0.003")
    openrouter.queued_lookups.extend([not_found(), error_reply(503, "busy")])
    openrouter.queued.extend([dropped_midway(), failed_midway("upstream died")])
    openrouter.queued.append(completion("done", cost=0.001))
    result = openrouter.teacher(backoff_seconds=2).generate(REQUEST)
    assert (result.text, result.cost) == ("done", Decimal("0.007"))
    assert openrouter.lookups == [GENERATION] * 4
    assert openrouter.slept[2:] == [2, 4]


def test_a_failure_after_every_attempt_carries_what_the_attempts_cost(
    openrouter: FakeOpenRouter,
) -> None:
    openrouter.generations[GENERATION] = Decimal("0.002")
    openrouter.queued.extend([dropped_midway(), failed_midway("upstream died")])
    with pytest.raises(TeacherError, match="upstream died") as raised:
        openrouter.teacher(attempts=2).generate(REQUEST)
    assert raised.value.cost == Decimal("0.004")


def test_an_attempt_whose_cost_is_not_found_in_time_fails_the_request_with_what_it_spent(
    openrouter: FakeOpenRouter,
) -> None:
    openrouter.queued.extend([dropped_midway(), completion("done", cost=0.001)])
    with pytest.raises(
        TeacherError, match=f"the cost of {GENERATION} could not be looked up in"
    ) as raised:
        openrouter.teacher().generate(REQUEST)
    assert raised.value.cost == Decimal("0.001")
    assert sum(openrouter.slept[1:-1]) < COST_LOOKUP_SECONDS <= sum(openrouter.slept[1:])
    assert len(openrouter.requests) == 2


def test_a_lookup_only_the_user_can_fix_fails_the_request_at_once(
    openrouter: FakeOpenRouter,
) -> None:
    openrouter.queued_lookups.append(error_reply(401, "bad key"))
    openrouter.queued.append(dropped_midway())
    with pytest.raises(TeacherError, match=r"could not be looked up: .*401 bad key"):
        openrouter.teacher().generate(REQUEST)
    assert openrouter.lookups == [GENERATION]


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
