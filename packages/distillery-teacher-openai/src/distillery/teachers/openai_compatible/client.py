"""The ``openai_compatible`` teacher: chat completions from an OpenAI-compatible API (ADR-0013,
ADR-0046, ADR-0064, ADR-0067).

OpenRouter is the default endpoint. With ``api: openrouter`` the client needs an endpoint that
reports each completion's cost in ``usage.cost`` and each generation's cost at ``/generation``, as
OpenRouter does, because every completion is booked in the run's ledger, and every request asks to
be routed only to providers that support all its parameters. With ``api: openai`` it speaks the
plain OpenAI dialect of free tiers such as NVIDIA NIM, and of self-hosted servers: it sends only the
standard parameters, and every completion costs nothing. Completions are streamed, so one may take
as long as it needs while its parts keep arriving. Requests that time out, are rate limited, fail on
the provider's side or stop arriving midway are sent again after a random wait that doubles in range
each time (exponential backoff with full jitter), except when OpenRouter's daily cap of free-model
requests is spent, which raises ``TeacherQuotaError`` at once. What an attempt the provider started
but did not finish cost is looked up once the request ends, for up to ``COST_LOOKUP_SECONDS``, and
added to the request's cost.
"""

import random
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Final

import httpx
from pydantic import Field, SecretStr, ValidationError

from distillery.core.api import (
    FrozenModel,
    GenerationRequest,
    GenerationResult,
    ReasoningEffort,
    TeacherError,
    TeacherQuotaError,
    TeacherRejectedError,
)
from distillery.http import Reply, Service, connect

OPENROUTER_URL: Final = "https://openrouter.ai/api/v1"
MAX_BACKOFF_SECONDS: Final = 60.0
"""The longest wait before a retry, and between lookups of a generation's cost."""
COST_LOOKUP_SECONDS: Final = 1800.0
"""How long the cost of a generation cut off midway is looked up for: OpenRouter records it
only minutes after it ends, 12 to 24 minutes for those seen on 2026-12-20."""

_RETRIED: Final = frozenset({408, 429})
"""Statuses below 500 worth sending again: a timeout and a rate limit."""
_REJECTED: Final = frozenset({401, 402, 404})
"""Statuses no request gets past until the user acts: a bad key, no credit, and a model the
account cannot use, unknown or excluded by its data policy."""
_DAILY_CAP: Final = "free-models-per-day"
"""What OpenRouter's rate-limit reply names when the account's daily cap of requests to free
models is spent, until midnight UTC."""
_CUT_SHORT: Final = "length"
_PROVIDER_FAILED: Final = "error"
_DONE: Final = "[DONE]"
"""The data of the server-sent event that ends a streamed completion."""
_DATA: Final = "data:"


class Api(StrEnum):
    """The dialect an endpoint speaks."""

    OPENROUTER = "openrouter"
    """OpenRouter's: routing and reasoning parameters, and the cost of every completion."""
    OPENAI = "openai"
    """The plain OpenAI dialect of a free tier or a self-hosted server, whose completions cost
    nothing."""


class OpenAICompatibleSettings(FrozenModel):
    """The settings of the ``openai_compatible`` teacher."""

    api_key: SecretStr
    """A reference such as ``secret://OPENROUTER_API_KEY``, resolved by the core (ADR-0019)."""
    base_url: str = OPENROUTER_URL
    api: Api = Api.OPENROUTER
    timeout_seconds: float = Field(default=600, gt=0)
    """How long to wait for a reply to start, and then for each next part of it."""
    attempts: int = Field(default=5, ge=1)
    """How many times a request is sent before a failure a retry may get past is given up on."""
    backoff_seconds: float = Field(default=2, gt=0)
    """The range of the first wait before a retry; each later range is twice the one before, up
    to ``MAX_BACKOFF_SECONDS``."""


class _RetryableError(TeacherError):
    """A failure a retry may get past: no reply, a reply that cannot be read or stops arriving,
    a timeout, a rate limit or a failure on the provider's side."""


class _ErrorBody(Reply):
    message: str


class _ErrorReply(Reply):
    error: _ErrorBody


class _Delta(Reply):
    content: str | None = None
    reasoning: str | None = None
    """The reasoning, as OpenRouter names it."""
    reasoning_content: str | None = None
    """The reasoning, as vLLM-based servers such as NVIDIA NIM name it."""


class _Choice(Reply):
    delta: _Delta = _Delta()
    finish_reason: str | None = None


class _CompletionDetails(Reply):
    reasoning_tokens: int = 0


class _Usage(Reply):
    prompt_tokens: int
    completion_tokens: int
    completion_tokens_details: _CompletionDetails = _CompletionDetails()
    cost: Decimal | None = None


class _Chunk(Reply):
    """One server-sent event of a streamed completion."""

    id: str | None = None
    provider: str | None = None
    choices: tuple[_Choice, ...] = ()
    usage: _Usage | None = None
    error: _ErrorBody | None = None


class _Generation(Reply):
    total_cost: Decimal


class _GenerationReply(Reply):
    data: _Generation


@dataclass
class _Received:
    """What has arrived of one attempt at a streamed completion."""

    generation: str | None = None
    """The id the provider gave the completion, once its first part arrived."""
    provider: str = ""
    text: list[str] = field(default_factory=list[str])
    reasoning: list[str] = field(default_factory=list[str])
    finish_reason: str | None = None
    usage: _Usage | None = None
    error: str = ""

    def add(self, chunk: _Chunk) -> None:
        self.generation = self.generation or chunk.id
        self.provider = chunk.provider or self.provider
        for choice in chunk.choices:
            self.text.append(choice.delta.content or "")
            self.reasoning.append(choice.delta.reasoning or choice.delta.reasoning_content or "")
            self.finish_reason = choice.finish_reason or self.finish_reason
        self.usage = chunk.usage or self.usage
        self.error = chunk.error.message if chunk.error else self.error

    def result(self, model: str, settings: OpenAICompatibleSettings) -> GenerationResult:
        """The completion that arrived. Raises ``_RetryableError`` if the provider failed or
        it stopped arriving before it ended: on OpenRouter, before its usage did."""
        if self.finish_reason == _PROVIDER_FAILED:
            raise _RetryableError(
                f"{model}: the provider failed during the completion: {self.error}"
            )
        if settings.api is Api.OPENAI:
            return self._free(model)
        if self.usage is None:
            raise _RetryableError(f"{model}: the completion stopped arriving before it ended")
        if self.usage.cost is None:
            raise TeacherRejectedError(
                f"{settings.base_url} does not report the cost of a completion"
            )
        return self._completed(self.usage, self.usage.cost)

    def _free(self, model: str) -> GenerationResult:
        """The completion of an endpoint that prices nothing, whose usage is optional."""
        if self.finish_reason is None:
            raise _RetryableError(f"{model}: the completion stopped arriving before it ended")
        usage = self.usage or _Usage(prompt_tokens=0, completion_tokens=0)
        return self._completed(usage, Decimal(0))

    def _completed(self, usage: _Usage, cost: Decimal) -> GenerationResult:
        return GenerationResult(
            text="".join(self.text),
            reasoning="".join(self.reasoning),
            truncated=self.finish_reason == _CUT_SHORT,
            input_tokens=usage.prompt_tokens,
            output_tokens=usage.completion_tokens,
            reasoning_tokens=usage.completion_tokens_details.reasoning_tokens,
            provider=self.provider,
            cost=cost,
        )


class _Provider(Service):
    """The chat completions API, whose failures raise the error their status calls for."""

    def failed(self, response: httpx.Response) -> Exception:
        message = self.describe(response)
        status = response.status_code
        if status in _REJECTED:
            return TeacherRejectedError(message)
        if status == 429 and _DAILY_CAP in message:
            return TeacherQuotaError(message)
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
        unpriced: list[str] = []
        try:
            result = self._complete(request, unpriced)
        except TeacherError as error:
            error.cost += self._costs_of(unpriced, error.cost)
            raise
        return result.model_copy(
            update={"cost": result.cost + self._costs_of(unpriced, result.cost)}
        )

    def _complete(self, request: GenerationRequest, unpriced: list[str]) -> GenerationResult:
        """The completion, sent again after each failure a retry may get past. Its cost, or the
        ``TeacherError``'s, includes what failed attempts reported; on OpenRouter, the
        generations of those that reported nothing are added to ``unpriced``."""
        spent = Decimal(0)
        attempt = 0
        while True:
            received = _Received()
            try:
                result = self._attempt(request, received)
            except TeacherError as error:
                if self._settings.api is Api.OPENROUTER:
                    spent += _cost_reported(received, unpriced)
                attempt += 1
                if attempt == self._settings.attempts or not isinstance(error, _RetryableError):
                    error.cost = spent
                    raise
                self._sleep(random.uniform(0, self._backoff_limit(attempt - 1)))
            else:
                return result.model_copy(update={"cost": result.cost + spent})

    def _backoff_limit(self, attempt: int) -> float:
        """The longest wait after ``attempt`` earlier tries."""
        return min(MAX_BACKOFF_SECONDS, self._settings.backoff_seconds * 2**attempt)

    def _attempt(self, request: GenerationRequest, received: _Received) -> GenerationResult:
        body = request_body(request, self._settings.api)
        with self._api.stream("POST", "/chat/completions", json=body) as reply:
            for event in _events(reply.iter_lines()):
                if event == _DONE:
                    break
                try:
                    received.add(_Chunk.model_validate_json(event))
                except ValidationError as error:
                    raise _RetryableError(f"{request.model}: unreadable part: {error}") from None
        return received.result(request.model, self._settings)

    def _costs_of(self, generations: list[str], spent: Decimal) -> Decimal:
        """What ``generations`` cost, looked up. Raises ``TeacherError`` carrying ``spent`` and
        the costs found before if one cannot be looked up."""
        total = Decimal(0)
        for generation in generations:
            total += self._looked_up_cost(generation, spent + total)
        return total

    def _looked_up_cost(self, generation: str, spent: Decimal) -> Decimal:
        """The cost of ``generation``, asked for again after growing waits while the endpoint
        does not know it yet or fails in a way a retry may get past, for up to
        ``COST_LOOKUP_SECONDS``. Raises ``TeacherError`` carrying ``spent`` if it is not found."""
        waited = 0.0
        attempt = 0
        while True:
            try:
                response = self._api.request("GET", "/generation", params={"id": generation})
                if response.status_code != httpx.codes.NOT_FOUND.value:
                    return self._api.parse(response, _GenerationReply).data.total_cost
                failure = "not found"
            except _RetryableError as error:
                failure = str(error)
            except TeacherError as error:
                raise TeacherError(
                    f"the cost of {generation} could not be looked up: {error}", spent
                ) from None
            if waited >= COST_LOOKUP_SECONDS:
                raise TeacherError(
                    f"the cost of {generation} could not be looked up in "
                    f"{COST_LOOKUP_SECONDS:.0f} seconds: {failure}",
                    spent,
                )
            wait = self._backoff_limit(attempt)
            self._sleep(wait)
            waited += wait
            attempt += 1


def _cost_reported(received: _Received, unpriced: list[str]) -> Decimal:
    """What the failed attempt ``received`` reported it cost: its usage's cost, or nothing,
    adding its generation to ``unpriced`` when the provider started one."""
    if received.usage is not None:
        return received.usage.cost or Decimal(0)
    if received.generation is not None:
        unpriced.append(received.generation)
    return Decimal(0)


def _events(lines: Iterable[str]) -> Iterator[str]:
    """The data of each server-sent event in ``lines``; comments and other fields are skipped."""
    data: list[str] = []
    for line in lines:
        if line.startswith(_DATA):
            data.append(line.removeprefix(_DATA).removeprefix(" "))
        elif not line and data:
            yield "\n".join(data)
            data = []
    if data:
        yield "\n".join(data)


def request_body(request: GenerationRequest, api: Api) -> dict[str, object]:
    """The chat completions body that streams ``request`` in ``api``'s dialect: on OpenRouter,
    routed only to providers that support every parameter it sends; in the plain dialect,
    asking for the usage at the end of the stream, and with ``reasoning_effort`` only when the
    request reasons."""
    body: dict[str, object] = {
        "model": request.model,
        "messages": [message.model_dump(mode="json") for message in request.messages],
        "max_tokens": request.max_tokens,
        "temperature": request.temperature,
        "stream": True,
    }
    if api is Api.OPENROUTER:
        body["reasoning"] = {"effort": request.reasoning.value}
        body["provider"] = {"require_parameters": True}
    else:
        body["stream_options"] = {"include_usage": True}
        if request.reasoning is not ReasoningEffort.NONE:
            body["reasoning_effort"] = request.reasoning.value
    return body
