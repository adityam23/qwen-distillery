"""An in-process stand-in for the parts of OpenRouter's API the teacher uses: streamed chat
completions and the cost of a generation. It also takes requests in the plain OpenAI dialect."""

import json
from collections import deque
from decimal import Decimal
from typing import Any, Final

import httpx

from distillery.core.api import GenerationRequest, TeacherClient, TeacherError
from distillery.http.testing import FakeService, dropped_reply, json_body
from distillery.teachers.openai_compatible.client import (
    OpenAICompatibleSettings,
    OpenAICompatibleTeacher,
)

_URL: Final = "https://openrouter.test/api/v1"
GENERATION: Final = "gen-1"
"""The id of every completion the stand-in streams."""
PROVIDER: Final = "FakeProvider"
"""The provider every completion the stand-in streams names."""


class FakeOpenRouter(FakeService):
    """Streams completions in OpenRouter's shape with what ``models`` answers, such as the core's
    ``EchoTeacher``, and answers a ``400`` for a model it does not serve. It keeps every body
    sent in ``requests`` and answers with the replies in ``queued`` first, one per request. It
    answers a lookup of a generation's cost with the replies in ``queued_lookups`` first, then
    from ``generations``, and keeps each id looked up in ``lookups``.
    ``slept`` holds the waits of the teachers it made."""

    url = _URL

    def __init__(self, models: TeacherClient) -> None:
        super().__init__()
        self._models = models
        self.requests: list[dict[str, Any]] = []
        self.queued: deque[httpx.Response] = deque()
        self.generations: dict[str, Decimal] = {}
        self.queued_lookups: deque[httpx.Response] = deque()
        self.lookups: list[str] = []
        self.slept: list[float] = []

    def teacher(self, **settings: Any) -> OpenAICompatibleTeacher:
        config = OpenAICompatibleSettings.model_validate(
            {"api_key": "sk-test", "base_url": _URL, **settings}
        )
        return OpenAICompatibleTeacher(config, self.client(), sleep=self.slept.append)

    def answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/generation"):
            return self._generation(request.url.params["id"])
        body = json_body(request)
        self.requests.append(body)
        if self.queued:
            return self.queued.popleft()
        try:
            result = self._models.generate(_request(body))
        except TeacherError:
            return error_reply(400, f"{body['model']} is not a valid model ID")
        return completion(
            result.text,
            "length" if result.truncated else "stop",
            prompt_tokens=result.input_tokens,
            completion_tokens=result.output_tokens,
            reasoning_tokens=result.reasoning_tokens,
            cost=float(result.cost),
        )

    def failed(self, status: int) -> httpx.Response:
        return error_reply(status, "busy")

    def _generation(self, generation: str) -> httpx.Response:
        self.lookups.append(generation)
        if self.queued_lookups:
            return self.queued_lookups.popleft()
        cost = self.generations.get(generation)
        if cost is None:
            return not_found()
        return httpx.Response(200, json={"data": {"id": generation, "total_cost": float(cost)}})


def completion(
    content: str | None,
    finish_reason: str = "stop",
    *,
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
    reasoning_tokens: int = 1,
    cost: float | None = 0.00001,
) -> httpx.Response:
    """A streamed chat completion in OpenRouter's shape: its reasoning, its answer, then its
    usage; ``cost=None`` leaves the cost out."""
    usage: dict[str, Any] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "completion_tokens_details": {"reasoning_tokens": reasoning_tokens},
    }
    if cost is not None:
        usage["cost"] = cost
    chunks = [
        _chunk({"reasoning": "thought"}),
        _chunk({"content": content}, finish_reason),
        {**_chunk({}, finish_reason), "usage": usage},
    ]
    return httpx.Response(200, content=_stream(*chunks, done=True))


def failed_midway(message: str) -> httpx.Response:
    """A streamed completion the provider fails after its first part, as OpenRouter reports it."""
    failure = {**_chunk({}, "error"), "error": {"code": 502, "message": message}}
    return httpx.Response(200, content=_stream(_chunk({"content": "partial"}), failure))


def dropped_midway() -> httpx.Response:
    """A streamed completion whose connection drops after its first part."""
    return dropped_reply(_stream(_chunk({"reasoning": "thought"})))


def error_reply(status: int, message: str) -> httpx.Response:
    """An error reply in OpenRouter's shape."""
    return httpx.Response(status, json={"error": {"message": message, "code": status}})


def not_found() -> httpx.Response:
    """OpenRouter's reply to a lookup of a generation it has not recorded yet."""
    return error_reply(404, "Resource not found")


def _chunk(delta: dict[str, Any], finish_reason: str | None = None) -> dict[str, Any]:
    choice = {"index": 0, "delta": delta, "finish_reason": finish_reason}
    return {"id": GENERATION, "provider": PROVIDER, "choices": [choice]}


def _stream(*chunks: dict[str, Any], done: bool = False) -> bytes:
    events = [": OPENROUTER PROCESSING", *(f"data: {json.dumps(chunk)}" for chunk in chunks)]
    if done:
        events.append("data: [DONE]")
    return "".join(f"{event}\n\n" for event in events).encode()


def plain_completion(content: str, finish_reason: str | None = "stop") -> httpx.Response:
    """A streamed chat completion in the plain OpenAI dialect of a vLLM-based server such as
    NVIDIA NIM: its reasoning as ``reasoning_content``, its answer, and no usage; a
    ``finish_reason`` of ``None`` leaves the end out, as a dropped stream does."""
    chunks = [_chunk({"reasoning_content": "thought"}), _chunk({"content": content}, finish_reason)]
    return httpx.Response(200, content=_stream(*chunks, done=finish_reason is not None))


def _request(body: dict[str, Any]) -> GenerationRequest:
    effort = body["reasoning"]["effort"] if "reasoning" in body else body.get("reasoning_effort")
    asked = {
        "model": body["model"],
        "messages": body["messages"],
        "max_tokens": body["max_tokens"],
        "reasoning": effort or "none",
        "temperature": body["temperature"],
    }
    return GenerationRequest.model_validate_json(json.dumps(asked))
