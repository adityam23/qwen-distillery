"""Samples and a stand-in for vLLM, for tests of the ``eval`` stage."""

from collections.abc import Callable, Generator, Sequence
from pathlib import Path
from typing import Final

from pydantic import JsonValue

from distillery.core.api import EvalProblem
from distillery.engines.vllm.params import EvalParams
from distillery.engines.vllm.runtime import Answered, Sample

MODEL_COMMIT: Final = "a" * 40


def eval_params(**overrides: JsonValue) -> dict[str, JsonValue]:
    """The settings of a small ``eval`` stage on the ``WordDomain``'s ``words`` suite, as a plan
    holds them, with ``overrides``."""
    params: dict[str, JsonValue] = {
        "base_model": "Qwen/Qwen3.5-9B",
        "base_model_revision": MODEL_COMMIT,
        "domain": {"kind": "words"},
        "suite": "words",
        "sandbox": {"kind": "subprocess"},
        "max_tokens": 1024,
        "samples": 2,
    }
    return params | overrides


class FakeModel:
    """Answers ``answer(problem, sample)`` for each sample, finishing the problems in reverse
    order, one per generation step. Records what it was opened with, the problems it was asked
    to answer, and those it answered."""

    def __init__(self, answer: Callable[[EvalProblem, int], str]) -> None:
        self._answer = answer
        self.opened: list[tuple[Sequence[str], Path | None]] = []
        self.asked: list[list[str]] = []
        self.answered: list[str] = []
        self._samples = 0

    def open(
        self, params: EvalParams, problems: Sequence[EvalProblem], adapter: Path | None, _: Path
    ) -> "FakeModel":
        """An ``OpenModel``."""
        self.opened.append(([problem.id for problem in problems], adapter))
        self._samples = params.samples
        return self

    def answer(
        self, problems: Sequence[EvalProblem], stop: Callable[[], bool]
    ) -> Generator[Answered]:
        self.asked.append([problem.id for problem in problems])
        for problem in reversed(problems):
            if stop():
                return
            self.answered.append(problem.id)
            yield (
                problem,
                [
                    Sample(text=self._answer(problem, number), truncated=False)
                    for number in range(self._samples)
                ],
            )
