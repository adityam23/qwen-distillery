"""The ``solve`` stage: has each of the teacher models solve each problem ``select`` chose, in
Python, ``samples`` times (ADR-0071).

Each problem is asked the eval suite's question (``distillery.domains.coding.suite.prompt``), so
the student is trained on the questions it is scored on. Problems are asked in the order of their
ids, every completion of one before the next, so a stage that stops at its budget has finished
problems rather than parts of many. Each model is asked of the teacher plugin that serves it,
through the loop of ``distillery.domains.coding.asking``, within ``budget_usd``, and the
completions keep the models' reasoning, which ``summarise`` rewrites.

The stage passes ``select``'s set on and adds every completion it received, failed ones included,
in ``completions.jsonl.gz``. It checkpoints its completions every ``checkpoint_interval``, when
asked to stop and when a teacher's quota is spent, and asks only for the others when it resumes.
"""

import sys
from collections.abc import Mapping
from functools import partial
from typing import Final

from pydantic import Field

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
    write_records,
)
from distillery.domains.coding.asking import Asking, AskingParams, Call
from distillery.domains.coding.layout import TESTS_DIR
from distillery.domains.coding.records import Language, Problem
from distillery.domains.coding.stages import builder_program, input_set, write_set
from distillery.domains.coding.suite import prompt
from distillery.domains.coding.training import COMPLETIONS_FILE


class SolveParams(FixedDurationParams, AskingParams):
    samples: int = Field(default=4, ge=1)
    """How many solutions each model writes for each problem."""


PROGRAM: Final = builder_program(
    "distillery.domains.coding.stages.solve",
    SolveParams,
    one_input(StageKind.SELECT, unread=(f"{TESTS_DIR}/*",)),
)
"""What the ``solve`` entry point names."""


def run(context: StageContext, channel: StageChannel, teacher: TeacherClient | None = None) -> int:
    params = SolveParams.model_validate(context.params)
    given = input_set(context)
    problems = {problem.id: problem for problem in given.read_problems(Problem)}
    asking = Asking(
        params,
        context,
        channel,
        partial(_request, problems, params),
        teacher=teacher,
        keep_reasoning=True,
    )
    calls = [
        Call(problem_id=problem_id, model=model, part=Language.PYTHON, sample=sample)
        for problem_id in sorted(problems)
        for model in params.models
        for sample in range(params.samples)
    ]
    if (code := asking.ask(calls)) is not None:
        return code
    write_set(given, context.output_dir, channel, list(problems.values()), ())
    done = asking.work.done
    write_records(
        context.output_dir / COMPLETIONS_FILE, [done[c.id] for c in calls if c.id in done]
    )
    return 0


def _request(problems: Mapping[str, Problem], params: SolveParams, call: Call) -> GenerationRequest:
    question = ChatMessage(role=Role.USER, content=prompt(problems[call.problem_id]))
    return params.request(call.model, [question], params.temperature, call.sample)


if __name__ == "__main__":
    sys.exit(stage_main(run, sys.argv[1:], prog="distillery-solve"))
