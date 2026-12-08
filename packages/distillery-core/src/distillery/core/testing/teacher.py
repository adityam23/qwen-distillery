"""A teacher that answers in process, for tests."""

from decimal import Decimal
from typing import Final

from distillery.core.api.teacher import (
    GenerationRequest,
    GenerationResult,
    TeacherError,
)

ECHO_MODEL: Final = "fake/echo"
"""The one model ``EchoTeacher`` serves."""

_PRICE_PER_TOKEN: Final = Decimal("0.000001")


class EchoTeacher:
    """Answers each request with the words of its last message, a word per token, cut to the
    tokens left after the reasoning cap, and charges a millionth of a dollar per token."""

    def generate(self, request: GenerationRequest) -> GenerationResult:
        if request.model != ECHO_MODEL:
            raise TeacherError(f"{request.model} is not a model of the echo teacher")
        words = request.messages[-1].content.split()
        room = request.max_tokens - request.reasoning_tokens
        prompt = sum(len(message.content.split()) for message in request.messages)
        answer = words[:room]
        return GenerationResult(
            text=" ".join(answer),
            reasoning="",
            truncated=len(words) > room,
            input_tokens=prompt,
            output_tokens=len(answer),
            cost=_PRICE_PER_TOKEN * (prompt + len(answer)),
        )
