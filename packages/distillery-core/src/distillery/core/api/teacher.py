"""The TeacherClient interface for asking a teacher model for completions (ADR-0005, ADR-0013).

Every implementation must pass the conformance suite in
``distillery.core.testing.contracts.teacher``.
"""

from decimal import Decimal
from typing import Protocol, Self

from pydantic import Field, model_validator

from distillery.core.api._model import ApiModel
from distillery.core.api.eval import ChatMessage


class GenerationRequest(ApiModel):
    """One completion asked of a teacher. Reasoning is always on, within ``reasoning_tokens``
    (ADR-0013)."""

    model: str = Field(min_length=1)
    """The teacher as its provider names it, such as ``deepseek/deepseek-v4-flash``."""
    messages: tuple[ChatMessage, ...] = Field(min_length=1)
    max_tokens: int = Field(ge=2)
    """The most tokens the teacher may write, reasoning and answer together."""
    reasoning_tokens: int = Field(ge=1)
    """The most of ``max_tokens`` the teacher may spend reasoning."""
    temperature: float = Field(ge=0)

    @model_validator(mode="after")
    def _leaves_room_to_answer(self) -> Self:
        if self.reasoning_tokens >= self.max_tokens:
            raise ValueError("reasoning_tokens must be fewer than max_tokens")
        return self


class GenerationResult(ApiModel):
    """The teacher's completion, and what it cost."""

    text: str
    """The answer, without the reasoning; empty if the teacher wrote none."""
    reasoning: str
    truncated: bool
    """``max_tokens`` cut the completion short."""
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    """The tokens written, reasoning included."""
    cost: Decimal = Field(ge=0)
    """What the completion cost, in US dollars, as the provider reports it."""


class TeacherError(Exception):
    """The teacher gave no completion for a request. Other requests may still get one."""


class TeacherRejectedError(TeacherError):
    """The provider refuses every request until the user acts, for example because the key is
    invalid, the credit is spent or the model is not available to the account."""


class TeacherClient(Protocol):
    """Asks teacher models for completions."""

    def generate(self, request: GenerationRequest) -> GenerationResult:
        """The completion of ``request``. Raises ``TeacherRejectedError`` if no request can
        succeed until the user acts, and ``TeacherError`` if this one failed."""
        ...
