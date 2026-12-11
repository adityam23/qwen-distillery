"""The ``eval`` stage process: ``python -m distillery.engines.vllm.runtime --context <file>``
(ADR-0044, ADR-0060).

Every problem not yet done is queued in the model at once. As each problem's answers finish, a
background thread scores them in the sandbox while the model generates the rest, and the
results go into a ``WorkLog``, which checkpoints them every ``checkpoint_interval``. Asked to
stop, the stage abandons the answers still being generated, waits for those being scored,
checkpoints and exits with ``EXIT_RESUMABLE``. At the end it writes every problem's answers and
verdicts to ``results.jsonl.gz`` and the scores to ``scores.json`` in the output directory, and
reports the scores as metrics.

The model is opened only when a problem is left, by ``main`` through ``generator``.
"""

import json
import sys
import tempfile
from collections import deque
from collections.abc import Callable, Generator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from itertools import chain
from pathlib import Path
from typing import Final, Protocol

from distillery.core.api import (
    EXIT_RESUMABLE,
    DomainPack,
    Done,
    EvalAnswer,
    EvalProblem,
    EvalSuite,
    EvalVerdict,
    FrozenModel,
    PluginGroup,
    Progress,
    SandboxPool,
    StageChannel,
    StageContext,
    WorkLog,
    node_plugin,
    pass_at_1,
    stage_main,
    write_records,
)
from distillery.engines.vllm.params import EvalParams

RESULTS_FILE: Final = "results.jsonl.gz"
SCORES_FILE: Final = "scores.json"

THINK_END: Final = "</think>"
"""Where a Qwen model's thinking ends and its answer begins."""


class Sample(FrozenModel):
    """One answer the model generated, as it generated it."""

    text: str
    truncated: bool
    """Generation stopped at ``max_tokens``, not at the end of the answer."""


type Answered = tuple[EvalProblem, list[Sample]]
"""A problem with all its answers."""


class Model(Protocol):
    def answer(
        self, problems: Sequence[EvalProblem], stop: Callable[[], bool]
    ) -> Generator[Answered]:
        """Generates the answers to all of ``problems`` at once, and yields each problem with
        its answers as soon as they are all done, in the order they finish. ``stop`` is asked
        between generation steps; once it is true, nothing more is yielded. Closing the
        generator abandons the answers not yet done."""
        ...


type OpenModel = Callable[[EvalParams, Sequence[EvalProblem], Path | None, Path], Model]
"""Opens the model the params name, with the adapter in the directory given merged in when
there is one, ready to answer any of the problems; it may use the scratch directory given for as
long as the stage runs."""


class SampleResult(EvalVerdict):
    """The verdict on one answer, with the answer as the model generated it."""

    text: str
    truncated: bool


class ProblemResult(Done):
    """A problem's answers with their verdicts: ``id`` is the problem's."""

    samples: tuple[SampleResult, ...]


def final_answer(text: str, thinking: bool) -> str:
    """The answer in ``text`` without the thinking before it. With thinking on, an answer cut
    off before its thinking ended is empty."""
    _, end, answer = text.partition(THINK_END)
    if end:
        return answer
    return "" if thinking else text


def run(
    context: StageContext,
    params: EvalParams,
    channel: StageChannel,
    open_model: OpenModel,
    domain: DomainPack,
    sandbox: SandboxPool,
) -> int:
    """Scores the stage in ``context``, whose params are ``params``; returns the stage
    process's exit code."""
    suite = domain.eval_suite(params.suite)
    problems = suite.problems()
    work = WorkLog(context, channel, ProblemResult, params.checkpoint_interval)
    if remaining := [problem for problem in problems if problem.id not in work.done]:
        with tempfile.TemporaryDirectory(prefix="eval-") as scratch:
            model = open_model(params, problems, context.only_input(), Path(scratch))
            with closing(model.answer(remaining, channel.stop_requested)) as answered:
                _Scoring(suite, sandbox, params.thinking, work).score(answered)
        if channel.stop_requested() and len(work.done) < len(problems):
            work.save()
            return EXIT_RESUMABLE
    results = [work.done[problem.id] for problem in problems]
    scores = pass_at_1(problems, chain.from_iterable(result.samples for result in results))
    write_records(context.output_dir / RESULTS_FILE, results)
    (context.output_dir / SCORES_FILE).write_text(json.dumps(scores, indent=2, sort_keys=True))
    channel.report(Progress(step=len(results), metrics=scores))
    return 0


class _Scoring:
    """Scores answered problems on a thread of its own and records each result in the work log,
    in the order the problems were answered."""

    def __init__(
        self, suite: EvalSuite, sandbox: SandboxPool, thinking: bool, work: WorkLog[ProblemResult]
    ) -> None:
        self._suite = suite
        self._sandbox = sandbox
        self._thinking = thinking
        self._work = work

    def score(self, answered: Generator[Answered]) -> None:
        """Scores every problem ``answered`` yields, recording each result as soon as it and
        those before it are scored, and returns once all are recorded."""
        scored: deque[Future[ProblemResult]] = deque()
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="scoring") as scoring:
            for problem, samples in answered:
                scored.append(scoring.submit(self._score, problem, samples))
                while scored and scored[0].done():
                    self._work.record(scored.popleft().result())
            while scored:
                self._work.record(scored.popleft().result())

    def _score(self, problem: EvalProblem, samples: Sequence[Sample]) -> ProblemResult:
        answers = [
            EvalAnswer(
                problem_id=problem.id, sample=number, text=final_answer(s.text, self._thinking)
            )
            for number, s in enumerate(samples)
        ]
        verdicts = sorted(self._suite.score(answers, self._sandbox), key=lambda v: v.sample)
        return ProblemResult(
            id=problem.id,
            samples=tuple(
                SampleResult(text=s.text, truncated=s.truncated, **verdict.model_dump())
                for s, verdict in zip(samples, verdicts, strict=True)
            ),
        )


def _run_with_vllm(context: StageContext, channel: StageChannel) -> int:
    params = EvalParams.model_validate(context.params)
    domain = node_plugin(DomainPack, PluginGroup.DOMAINS, params.domain)
    from distillery.engines.vllm.generator import open_vllm

    return run(context, params, channel, open_vllm, domain, params.sandbox_pool())


if __name__ == "__main__":
    sys.exit(stage_main(_run_with_vllm, sys.argv[1:], prog="distillery-eval"))
