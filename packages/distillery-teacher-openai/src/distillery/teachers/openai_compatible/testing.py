"""An in-process stand-in for the parts of OpenRouter's chat completions API the teacher uses."""

import json
from collections import deque
from typing import Any, Final

import httpx

from distillery.core.api import GenerationRequest, TeacherClient, TeacherError
from distillery.http.testing import FakeService, json_body
from distillery.teachers.openai_compatible.client import (
    OpenAICompatibleSettings,
    OpenAICompatibleTeacher,
)

_URL: Final = "https://openrouter.test/api/v1"


class FakeOpenRouter(FakeService):
    """Answers in OpenRouter's shape with what ``models`` answers, such as the core's
    ``EchoTeacher``, and with a ``400`` for a model it does not serve. It keeps every body sent
    in ``requests`` and answers with the replies in ``queued`` first, one per request. ``slept``
    holds the waits of the teachers it made."""

    url = _URL

    def __init__(self, models: TeacherClient) -> None:
        super().__init__()
        self._models = models
        self.requests: list[dict[str, Any]] = []
        self.queued: deque[httpx.Response] = deque()
        self.slept: list[float] = []

    def teacher(self, **settings: Any) -> OpenAICompatibleTeacher:
        config = OpenAICompatibleSettings.model_validate(
            {"api_key": "sk-test", "base_url": _URL, **settings}
        )
        return OpenAICompatibleTeacher(config, self.client(), sleep=self.slept.append)

    def answer(self, request: httpx.Request) -> httpx.Response:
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
            cost=float(result.cost),
        )

    def failed(self, status: int) -> httpx.Response:
        return error_reply(status, "busy")


def completion(
    content: str | None,
    finish_reason: str = "stop",
    *,
    prompt_tokens: int = 10,
    completion_tokens: int = 5,
    cost: float | None = 0.00001,
) -> httpx.Response:
    """A chat completion reply in OpenRouter's shape; ``cost=None`` leaves the cost out."""
    usage: dict[str, Any] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }
    if cost is not None:
        usage["cost"] = cost
    choice = {
        "index": 0,
        "finish_reason": finish_reason,
        "message": {"role": "assistant", "content": content, "reasoning": "thought"},
    }
    return httpx.Response(200, json={"id": "gen-1", "choices": [choice], "usage": usage})


def error_reply(status: int, message: str) -> httpx.Response:
    """An error reply in OpenRouter's shape."""
    return httpx.Response(status, json={"error": {"message": message, "code": status}})


def _request(body: dict[str, Any]) -> GenerationRequest:
    asked = {
        "model": body["model"],
        "messages": body["messages"],
        "max_tokens": body["max_tokens"],
        "reasoning_tokens": body["reasoning"]["max_tokens"],
        "temperature": body["temperature"],
    }
    return GenerationRequest.model_validate_json(json.dumps(asked))
