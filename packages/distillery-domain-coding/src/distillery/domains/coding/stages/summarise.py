"""The ``summarise`` stage: has one teacher model rewrite the reasoning of each solution ``verify``
kept as the steps that lead to it, without the solver's false starts and loops (ADR-0071).

The one model in ``models`` is asked, through the loop of ``distillery.domains.coding.asking``,
within ``budget_usd``, for a summary of each solution, given its problem's statement, the
solver's reasoning and the program. A solution whose summary fails is dropped, and a problem left
without solutions is excluded.

The stage passes the set on without the excluded problems, and writes the solutions it summarised,
with their summaries, in ``solutions.jsonl.gz``. It checkpoints its completions every
``checkpoint_interval``, when asked to stop and when a teacher's quota is spent, and asks only for
the others when it resumes.
"""

import sys
from collections.abc import Mapping
from functools import partial
from typing import Final, Self

from pydantic import model_validator

from distillery.core.api import (
    ChatMessage,
    FixedDurationParams,
    GenerationRequest,
    Role,
    StageChannel,
    StageContext,
    StageKind,
    TeacherClient,
    one_input,
    stage_main,
)
from distillery.domains.coding.asking import Asking, AskingParams, Call
from distillery.domains.coding.layout import TESTS_DIR
from distillery.domains.coding.records import Exclusion, Problem
from distillery.domains.coding.stages import builder_program, input_set, write_set
from distillery.domains.coding.training import Solved, read_solutions, write_solutions

UNSUMMARISED: Final = "no summary of its solutions was written"


class SummariseParams(FixedDurationParams, AskingParams):
    """``models`` gives the one model that writes the summaries."""

    @model_validator(mode="after")
    def _one_model(self) -> Self:
        if len(self.models) != 1:
            raise ValueError(f"models must give exactly one model, got {sorted(self.models)}")
        return self

    @property
    def summariser(self) -> str:
        return next(iter(self.models))


PROGRAM: Final = builder_program(
    "distillery.domains.coding.stages.summarise",
    SummariseParams,
    one_input(StageKind.VERIFY, unread=(f"{TESTS_DIR}/*",)),
)
"""What the ``summarise`` entry point names."""


def run(context: StageContext, channel: StageChannel, teacher: TeacherClient | None = None) -> int:
    params = SummariseParams.model_validate(context.params)
    given = input_set(context)
    problems = {problem.id: problem for problem in given.read_problems(Problem)}
    solutions = {_call(solution, params).id: solution for solution in read_solutions(given.root)}
    asking = Asking(
        params, context, channel, partial(_request, problems, solutions, params), teacher=teacher
    )
    calls = [_call(solution, params) for solution in solutions.values()]
    if (code := asking.ask(calls)) is not None:
        return code
    done = asking.work.done
    summarised = [
        solution.model_copy(update={"summary": done[call_id].text.strip()})
        for call_id, solution in solutions.items()
        if call_id in done and done[call_id].failure is None and done[call_id].text.strip()
    ]
    kept = {solution.problem_id for solution in summarised}
    excluded = [Exclusion(id=p, reason=UNSUMMARISED) for p in problems if p not in kept]
    write_set(given, context.output_dir, channel, [problems[p] for p in sorted(kept)], excluded)
    write_solutions(context.output_dir, summarised)
    return 0


def summary_prompt(problem: Problem, solution: Solved) -> str:
    return (
        "Below are a programming problem, the reasoning of someone who solved it, and the "
        "Python program they wrote, which passes every test.\n\n"
        "Rewrite the reasoning as the steps that lead to this program, in the first person, as "
        "if thinking it through for the first time: what the problem asks, the observations "
        "that matter, the approach and why it is fast enough, and the details the program gets "
        "right. Leave out the false starts, repetitions and checks that led nowhere. Do not "
        "write the program again. Answer with the rewritten reasoning only.\n\n"
        f"# Problem\n\n{problem.statement.rstrip()}\n\n"
        f"# Reasoning\n\n{solution.reasoning.strip()}\n\n"
        f"# Program\n\n```python\n{solution.program.rstrip()}\n```"
    )


def _call(solution: Solved, params: SummariseParams) -> Call:
    return Call(problem_id=solution.problem_id, model=params.summariser, part=solution.id)


def _request(
    problems: Mapping[str, Problem],
    solutions: Mapping[str, Solved],
    params: SummariseParams,
    call: Call,
) -> GenerationRequest:
    solution = solutions[call.id]
    message = ChatMessage(
        role=Role.USER, content=summary_prompt(problems[solution.problem_id], solution)
    )
    return params.request(call.model, (message,), params.temperature)


if __name__ == "__main__":
    sys.exit(stage_main(run, sys.argv[1:], prog="distillery-summarise"))
