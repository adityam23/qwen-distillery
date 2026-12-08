"""Conformance suite for ``TeacherClient`` (ADR-0013).

Subclass ``TeacherClientContract`` and provide:

- ``teacher``: the client under test;
- ``model``: a model it serves, whose cheapest completions the suite asks for.
"""

import pytest

from distillery.core.api.eval import ChatMessage, Role
from distillery.core.api.teacher import (
    GenerationRequest,
    TeacherClient,
    TeacherError,
)

_LONG_ANSWER = "Count from 1 to 200, one number per line, and nothing else."


def _ask(model: str, content: str, *, max_tokens: int, reasoning_tokens: int) -> GenerationRequest:
    return GenerationRequest(
        model=model,
        messages=(ChatMessage(role=Role.USER, content=content),),
        max_tokens=max_tokens,
        reasoning_tokens=reasoning_tokens,
        temperature=0,
    )


class TeacherClientContract:
    """Behaviour every TeacherClient must show."""

    def test_a_completion_comes_with_its_usage_and_cost(
        self, teacher: TeacherClient, model: str
    ) -> None:
        result = teacher.generate(
            _ask(model, "Reply with exactly: ok", max_tokens=512, reasoning_tokens=128)
        )
        assert result.text
        assert not result.truncated
        assert result.input_tokens > 0
        assert result.output_tokens > 0
        assert result.cost >= 0

    def test_a_completion_cut_short_by_max_tokens_says_so(
        self, teacher: TeacherClient, model: str
    ) -> None:
        result = teacher.generate(_ask(model, _LONG_ANSWER, max_tokens=16, reasoning_tokens=8))
        assert result.truncated
        assert result.output_tokens <= 16

    def test_a_model_the_provider_does_not_know_raises(self, teacher: TeacherClient) -> None:
        with pytest.raises(TeacherError):
            teacher.generate(
                _ask("distillery/no-such-model", "hi", max_tokens=16, reasoning_tokens=8)
            )
