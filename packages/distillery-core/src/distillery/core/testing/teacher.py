"""A teacher that answers in process, for tests."""

import threading
from collections.abc import Mapping
from decimal import Decimal
from typing import Final

from distillery.core.api.eval import ChatMessage, Role
from distillery.core.api.teacher import (
    GenerationRequest,
    GenerationResult,
    ReasoningEffort,
    TeacherError,
)

ECHO_MODEL: Final = "fake/echo"
"""The one model ``EchoTeacher`` echoes for."""

REPLY_COST: Final = Decimal("0.01")
"""What ``EchoTeacher`` charges for a reply given as text."""

ECHO_PROVIDER: Final = "echo"
"""The provider ``EchoTeacher`` says served its completions."""

_PRICE_PER_TOKEN: Final = Decimal("0.000001")

type Reply = str | GenerationResult | TeacherError
"""A scripted reply: the answer's text, a whole result, or the error to raise."""


class EchoTeacher:
    """Answers a request whose model and last message ``replies`` holds with that reply: a text
    with some reasoning at ``REPLY_COST``, a result as it is, or an error raised. Answers any
    other request of ``ECHO_MODEL`` with the words of its last message, a word per token, cut
    to the tokens left after a reasoning budget, and charges a millionth of a dollar per token.
    Keeps every request in ``requests``, in the order they came, from any thread."""

    def __init__(self, replies: Mapping[tuple[str, str], Reply] | None = None) -> None:
        self._replies = dict(replies or {})
        self._lock = threading.Lock()
        self.requests: list[GenerationRequest] = []

    def generate(self, request: GenerationRequest) -> GenerationResult:
        with self._lock:
            self.requests.append(request)
        reply = self._replies.get((request.model, request.messages[-1].content))
        if isinstance(reply, TeacherError):
            raise reply
        if isinstance(reply, GenerationResult):
            return reply
        if isinstance(reply, str):
            return GenerationResult(
                text=reply,
                reasoning="Thinking it over.",
                truncated=False,
                input_tokens=1,
                output_tokens=1,
                reasoning_tokens=0,
                provider=ECHO_PROVIDER,
                cost=REPLY_COST,
            )
        return _echo(request)


def teacher_request(
    model: str, content: str, max_tokens: int = 64, reasoning: int | ReasoningEffort = 8
) -> GenerationRequest:
    """A request of ``model`` with ``content`` as its one user message, at temperature 0."""
    return GenerationRequest(
        model=model,
        messages=(ChatMessage(role=Role.USER, content=content),),
        max_tokens=max_tokens,
        reasoning=reasoning,
        temperature=0,
    )


def cut_short(output_tokens: int, cost: Decimal = REPLY_COST) -> GenerationResult:
    """A completion ``max_tokens`` cut short after ``output_tokens``, all of them reasoning."""
    return GenerationResult(
        text="",
        reasoning="",
        truncated=True,
        input_tokens=1,
        output_tokens=output_tokens,
        reasoning_tokens=output_tokens,
        provider=ECHO_PROVIDER,
        cost=cost,
    )


def _echo(request: GenerationRequest) -> GenerationResult:
    if request.model != ECHO_MODEL:
        raise TeacherError(f"{request.model} is not a model of the echo teacher")
    words = request.messages[-1].content.split()
    room = request.max_tokens - (request.reasoning if isinstance(request.reasoning, int) else 0)
    prompt = sum(len(message.content.split()) for message in request.messages)
    answer = words[:room]
    return GenerationResult(
        text=" ".join(answer),
        reasoning="",
        truncated=len(words) > room,
        input_tokens=prompt,
        output_tokens=len(answer),
        reasoning_tokens=0,
        provider=ECHO_PROVIDER,
        cost=_PRICE_PER_TOKEN * (prompt + len(answer)),
    )
