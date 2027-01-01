"""The ``dataset`` stage: writes the training set, one chat per solution ``summarise`` gave a
summary (ADR-0071).

Each chat is the eval suite's question about the problem (``distillery.domains.coding.suite.
prompt``) and an answer that thinks through the summary in a ``<think>`` block and then gives the
program in one ``python`` code block, as Qwen's reasoning models answer. The chats are written in
``train.jsonl.gz``, which ``train_sft`` trains on (ADR-0072), in the order of the solutions' ids;
the problems and their tests are not passed on. With no solution to write, the stage fails, since
Axolotl cannot load an empty training set and the run would otherwise fail only on the GPU node.
"""

import sys
from typing import Final

from distillery.core.api import (
    DATASET_FILE,
    ChatMessage,
    FixedDurationParams,
    Role,
    StageChannel,
    StageContext,
    StageKind,
    one_input,
    stage_main,
    write_records,
)
from distillery.domains.coding.layout import TESTS_DIR
from distillery.domains.coding.records import Problem
from distillery.domains.coding.stages import builder_program, input_set
from distillery.domains.coding.suite import prompt
from distillery.domains.coding.training import Chat, Solved, read_solutions

NOTHING_TO_TRAIN_ON: Final = (
    "no solution passed verify and was summarised, so there is nothing to train on"
)


class DatasetParams(FixedDurationParams):
    pass


PROGRAM: Final = builder_program(
    "distillery.domains.coding.stages.dataset",
    DatasetParams,
    one_input(StageKind.SUMMARISE, unread=(f"{TESTS_DIR}/*",)),
)
"""What the ``dataset`` entry point names."""


def run(context: StageContext, channel: StageChannel) -> int:  # noqa: ARG001
    DatasetParams.model_validate(context.params)
    given = input_set(context)
    problems = {problem.id: problem for problem in given.read_problems(Problem)}
    solutions = sorted(read_solutions(given.root), key=lambda solution: solution.id)
    if not solutions:
        raise ValueError(NOTHING_TO_TRAIN_ON)
    write_records(
        context.output_dir / DATASET_FILE,
        [chat(problems[solution.problem_id], solution) for solution in solutions],
    )
    return 0


def chat(problem: Problem, solution: Solved) -> Chat:
    """The chat that trains the student to answer ``problem`` with ``solution``."""
    if solution.summary is None:
        raise ValueError(f"solution {solution.id} has no summary")
    answer = (
        f"<think>\n{solution.summary.strip()}\n</think>\n\n"
        f"```python\n{solution.program.rstrip()}\n```"
    )
    return Chat(
        messages=(
            ChatMessage(role=Role.USER, content=prompt(problem)),
            ChatMessage(role=Role.ASSISTANT, content=answer),
        )
    )


if __name__ == "__main__":
    sys.exit(stage_main(run, sys.argv[1:], prog="distillery-dataset"))
