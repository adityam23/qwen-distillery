"""The ``openai_compatible`` teacher: chat completions from an OpenAI-compatible API (ADR-0013).

OpenRouter is the default endpoint. The client needs an endpoint that reports each completion's
cost in ``usage.cost``, as OpenRouter does, because every completion is booked in the run's
ledger. Requests that time out, are rate limited or fail on the provider's side are sent again
after a random wait that doubles in range each time (exponential backoff with full jitter).
"""

import random
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Final

import httpx
from pydantic import Field, SecretStr, ValidationError

from distillery.core.api import (
    FrozenModel,
    GenerationRequest,
    GenerationResult,
    TeacherError,
    TeacherRejectedError,
)
from distillery.http import Reply, Service, connect

OPENROUTER_URL: Final = "https://openrouter.ai/api/v1"
MAX_BACKOFF_SECONDS: Final = 60.0
"""The longest wait before a retry."""

_RETRIED: Final = frozenset({408, 429})
"""Statuses below 500 worth sending again: a timeout and a rate limit."""
_REJECTED: Final = frozenset({401, 402, 404})
"""Statuses no request gets past until the user acts: a bad key, no credit, and a model the
account cannot use, unknown or excluded by its data policy."""
_CUT_SHORT: Final = "length"
_PROVIDER_FAILED: Final = "error"


class OpenAICompatibleSettings(FrozenModel):
    """The settings of the ``openai_compatible`` teacher."""

    api_key: SecretStr
    """A reference such as ``secret://OPENROUTER_API_KEY``, resolved by the core (ADR-0019)."""
    base_url: str = OPENROUTER_URL
    timeout_seconds: float = Field(default=600, gt=0)
    """How long one completion may take, reasoning included."""
    attempts: int = Field(default=5, ge=1)
    """How many times a request is sent before a failure a retry may get past is given up on."""
    backoff_seconds: float = Field(default=2, gt=0)
    """The range of the first wait before a retry; each later range is twice the one before, up
    to ``MAX_BACKOFF_SECONDS``."""


class _RetryableError(TeacherError):
    """A failure a retry may get past: no reply, a reply that cannot be read, a timeout, a rate
    limit or a failure on the provider's side."""


class _ErrorBody(Reply):
    message: str


class _ErrorReply(Reply):
    error: _ErrorBody


class _Message(Reply):
    content: str | None = None
    reasoning: str | None = None


class _Choice(Reply):
    message: _Message
    finish_reason: str | None = None


class _Usage(Reply):
    prompt_tokens: int
    completion_tokens: int
    cost: Decimal | None = None


class _Completion(Reply):
    choices: tuple[_Choice, ...] = Field(min_length=1)
    usage: _Usage


class _Provider(Service):
    """The chat completions API, whose failures raise the error their status calls for."""

    def failed(self, response: httpx.Response) -> Exception:
        message = self.describe(response)
        status = response.status_code
        if status in _REJECTED:
            return TeacherRejectedError(message)
        if status in _RETRIED or status >= httpx.codes.INTERNAL_SERVER_ERROR:
            return _RetryableError(message)
        return TeacherError(message)

    def detail(self, response: httpx.Response) -> str:
        try:
            return _ErrorReply.model_validate_json(response.content).error.message
        except ValidationError:
            return super().detail(response)


class OpenAICompatibleTeacher:
    def __init__(
        self,
        settings: OpenAICompatibleSettings,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings
        self._sleep = sleep
        client = client or connect(
            settings.base_url,
            timeout_seconds=settings.timeout_seconds,
            headers={"Authorization": f"Bearer {settings.api_key.get_secret_value()}"},
        )
        self._api = _Provider(client, _RetryableError)

    def generate(self, request: GenerationRequest) -> GenerationResult:
        for attempt in range(self._settings.attempts - 1):
            try:
                return self._complete(request)
            except _RetryableError:
                self._sleep(self._backoff(attempt))
        return self._complete(request)

    def _backoff(self, attempt: int) -> float:
        return random.uniform(
            0, min(MAX_BACKOFF_SECONDS, self._settings.backoff_seconds * 2**attempt)
        )

    def _complete(self, request: GenerationRequest) -> GenerationResult:
        response = self._api.request("POST", "/chat/completions", json=request_body(request))
        completion = self._api.parse(response, _Completion)
        choice, usage = completion.choices[0], completion.usage
        if choice.finish_reason == _PROVIDER_FAILED:
            raise _RetryableError(f"{request.model}: the provider failed during the completion")
        if usage.cost is None:
            raise TeacherRejectedError(
                f"{self._settings.base_url} does not report the cost of a completion"
            )
        return GenerationResult(
            text=choice.message.content or "",
            reasoning=choice.message.reasoning or "",
            truncated=choice.finish_reason == _CUT_SHORT,
            input_tokens=usage.prompt_tokens,
            output_tokens=usage.completion_tokens,
            cost=usage.cost,
        )


def request_body(request: GenerationRequest) -> dict[str, object]:
    """The chat completions body that asks for ``request``."""
    return {
        "model": request.model,
        "messages": [message.model_dump(mode="json") for message in request.messages],
        "max_tokens": request.max_tokens,
        "reasoning": {"max_tokens": request.reasoning_tokens},
        "temperature": request.temperature,
    }
