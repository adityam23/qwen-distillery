"""The TeacherClient interface for asking a teacher model for completions (ADR-0005, ADR-0013),
and ``CachedTeacher``, which keeps them in the store for later runs (ADR-0066).

Every implementation must pass the conformance suite in
``distillery.core.testing.contracts.teacher``.
"""

import hashlib
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Final, Protocol, Self

from pydantic import Field, model_validator

from distillery.core.api._model import ApiModel
from distillery.core.api.documents import find_document, put_document
from distillery.core.api.eval import ChatMessage
from distillery.core.api.store import ArtifactStore

KEPT_COMPLETIONS: Final = "teacher/completions/"


class ReasoningEffort(StrEnum):
    """How hard a teacher reasons, as OpenRouter names the levels; each model accepts some."""

    NONE = "none"
    MINIMAL = "minimal"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    XHIGH = "xhigh"
    MAX = "max"


class GenerationRequest(ApiModel):
    """One completion asked of a teacher (ADR-0013, ADR-0067)."""

    model: str = Field(min_length=1)
    """The teacher as its provider names it, such as ``deepseek/deepseek-v4-flash``."""
    messages: tuple[ChatMessage, ...] = Field(min_length=1)
    max_tokens: int = Field(ge=2)
    """The most tokens the teacher may write, reasoning and answer together."""
    reasoning: Annotated[int, Field(ge=1)] | ReasoningEffort
    """The most of ``max_tokens`` the teacher may spend reasoning, which only some models keep
    to, or how hard it reasons, which reserves a share of ``max_tokens`` for reasoning."""
    temperature: float = Field(ge=0)
    sample: int = Field(default=0, ge=0)
    """Which of several completions of the same request this is. Teachers ignore it; a cache
    that keeps completions keeps each sample apart."""

    @model_validator(mode="after")
    def _leaves_room_to_answer(self) -> Self:
        if isinstance(self.reasoning, int) and self.reasoning >= self.max_tokens:
            raise ValueError("a reasoning budget must be fewer tokens than max_tokens")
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
    reasoning_tokens: int = Field(ge=0)
    """The part of ``output_tokens`` spent reasoning."""
    provider: str
    """Who served the completion, such as ``DeepInfra``; empty when the endpoint does not say."""
    cost: Decimal = Field(ge=0)
    """What the request cost, in US dollars, as the provider reports it, including attempts
    that failed after the provider started them."""


class TeacherError(Exception):
    """The teacher gave no completion for a request. Other requests may still get one. ``cost``
    is what the request cost nonetheless, for attempts the provider started and bills."""

    def __init__(self, message: str, cost: Decimal = Decimal(0)) -> None:
        super().__init__(message)
        self.cost = cost


class TeacherRejectedError(TeacherError):
    """The provider refuses every request until the user acts, for example because the key is
    invalid, the credit is spent or the model is not available to the account."""


class TeacherClient(Protocol):
    """Asks teacher models for completions."""

    def generate(self, request: GenerationRequest) -> GenerationResult:
        """The completion of ``request``. Raises ``TeacherRejectedError`` if no request can
        succeed until the user acts, and ``TeacherError`` if this one failed."""
        ...


class _Kept(ApiModel):
    request: GenerationRequest
    result: GenerationResult

    def answers(self, request: GenerationRequest) -> bool:
        """Whether ``result`` is what ``request``, which differs at most in ``max_tokens``,
        would get: a whole completion that fits in its ``max_tokens``, or one cut short at a
        ``max_tokens`` no lower than its own."""
        if self.result.truncated:
            return self.request.max_tokens >= request.max_tokens
        return self.result.output_tokens <= request.max_tokens


class CachedTeacher:
    """Asks ``teacher`` for completions and keeps each in ``store`` under
    ``teacher/completions/<sha256>.json``, the digest of its request without ``max_tokens``.
    Answers a request from a kept completion, at no cost, when its ``max_tokens`` could not
    have changed it, so that a later run asks again only for completions that failed or were
    cut short at a lower limit than it gives. A completion asked again replaces the one kept;
    a failed request keeps nothing."""

    def __init__(self, teacher: TeacherClient, store: ArtifactStore) -> None:
        self._teacher = teacher
        self._store = store

    def generate(self, request: GenerationRequest) -> GenerationResult:
        key = _kept_key(request)
        kept = find_document(self._store, key, _Kept)
        if kept is not None and kept.answers(request):
            return kept.result.model_copy(update={"cost": Decimal(0)})
        result = self._teacher.generate(request)
        put_document(self._store, key, _Kept(request=request, result=result))
        return result


def _kept_key(request: GenerationRequest) -> str:
    digest = hashlib.sha256(request.model_dump_json(exclude={"max_tokens"}).encode()).hexdigest()
    return f"{KEPT_COMPLETIONS}{digest}.json"
