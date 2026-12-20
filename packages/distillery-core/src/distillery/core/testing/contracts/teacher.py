"""Conformance suite for ``TeacherClient`` (ADR-0013).

Subclass ``TeacherClientContract`` and provide:

- ``teacher``: the client under test;
- ``model``: a model it serves, whose cheapest completions the suite asks for.
"""

import pytest

from distillery.core.api.teacher import TeacherClient, TeacherError
from distillery.core.testing.teacher import teacher_request

_LONG_ANSWER = "Count from 1 to 200, one number per line, and nothing else."


class TeacherClientContract:
    """Behaviour every TeacherClient must show."""

    def test_a_completion_comes_with_its_usage_and_cost(
        self, teacher: TeacherClient, model: str
    ) -> None:
        result = teacher.generate(teacher_request(model, "Reply with exactly: ok", 512, 128))
        assert result.text
        assert not result.truncated
        assert result.input_tokens > 0
        assert result.output_tokens > 0
        assert 0 <= result.reasoning_tokens <= result.output_tokens
        assert result.cost >= 0

    def test_a_completion_cut_short_by_max_tokens_says_so(
        self, teacher: TeacherClient, model: str
    ) -> None:
        result = teacher.generate(teacher_request(model, _LONG_ANSWER, 16, 8))
        assert result.truncated
        assert result.output_tokens <= 16

    def test_a_model_the_provider_does_not_know_raises(self, teacher: TeacherClient) -> None:
        with pytest.raises(TeacherError):
            teacher.generate(teacher_request("distillery/no-such-model", "hi", 16, 8))
