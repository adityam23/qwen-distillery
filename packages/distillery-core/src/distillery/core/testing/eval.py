"""An eval suite and a domain pack small enough to score in a test."""

from collections.abc import Iterator, Sequence

from distillery.core.api.eval import (
    ChatMessage,
    EvalAnswer,
    EvalProblem,
    EvalSuite,
    EvalVerdict,
    Role,
)
from distillery.core.api.sandbox import SandboxPool
from distillery.core.testing.samples import python_request

WORDS = ("alpha", "beta", "gamma")


class WordSuite:
    """Problems that each ask for a Python program printing one word. An answer passes when,
    run in the sandbox, it exits cleanly and prints that word."""

    def __init__(self, words: Sequence[str] = WORDS) -> None:
        self._words = {f"print-{word}": word for word in words}
        self._problems = tuple(
            EvalProblem(
                id=problem_id,
                messages=(
                    ChatMessage(
                        role=Role.USER, content=f"Write a Python program that prints {word}."
                    ),
                ),
                labels={"length": str(len(word))},
            )
            for problem_id, word in self._words.items()
        )

    def problems(self) -> Sequence[EvalProblem]:
        return self._problems

    def score(self, answers: Sequence[EvalAnswer], sandbox: SandboxPool) -> Iterator[EvalVerdict]:
        expected = {_request_id(answer): self._words[answer.problem_id] for answer in answers}
        by_request = {_request_id(answer): answer for answer in answers}
        requests = [python_request(_request_id(answer), answer.text) for answer in answers]
        for result in sandbox.run(requests):
            answer = by_request[result.id]
            printed = result.stdout.decode(errors="replace").strip()
            yield EvalVerdict(
                problem_id=answer.problem_id,
                sample=answer.sample,
                passed=result.exit_code == 0 and printed == expected[result.id],
                detail=f"exit {result.exit_code}, printed {printed[:40]!r}",
            )

    @staticmethod
    def solve(problem: EvalProblem) -> str:
        """A correct answer to ``problem``."""
        word = problem.id.removeprefix("print-")
        return f"print({word!r})"


def _request_id(answer: EvalAnswer) -> str:
    return f"{answer.problem_id}/{answer.sample}"


class WordDomain:
    """A domain pack whose only eval suite is a ``WordSuite``."""

    def suite_names(self) -> Sequence[str]:
        return ("words",)

    def eval_suite(self, name: str) -> EvalSuite:
        if name != "words":
            raise KeyError(name)
        return WordSuite()
