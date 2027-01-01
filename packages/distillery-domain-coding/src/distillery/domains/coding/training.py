"""The files the stages that build the training set add to a coding set (ADR-0071).

``select`` writes a coding set of training problems, in the layout of
``distillery.domains.coding.layout``. Each later stage passes the set on, its problems and the
problems' tests, and adds its own file::

    completions.jsonl.gz   solve: every completion the solvers gave
    solutions.jsonl.gz     verify: the solutions kept; summarise: with their summaries
    train.jsonl.gz         dataset: one chat per solution
"""

from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Final

from distillery.core.api import ChatMessage, FrozenModel, read_records, write_records

COMPLETIONS_FILE: Final = "completions.jsonl.gz"
SOLUTIONS_FILE: Final = "solutions.jsonl.gz"
DATASET_FILE: Final = "train.jsonl.gz"


class Solved(FrozenModel):
    """A solution that passed every test of its problem: ``id`` is its completion's."""

    id: str
    problem_id: str
    model: str
    program: str
    reasoning: str
    """What the solver thought before it answered, or, for a model that does not say, its answer
    around the program."""
    summary: str | None = None
    """The reasoning rewritten as the steps to the solution; ``None`` until ``summarise``."""


def write_solutions(root: Path, solutions: Iterable[Solved]) -> None:
    write_records(root / SOLUTIONS_FILE, solutions)


def read_solutions(root: Path) -> Iterator[Solved]:
    return read_records(root / SOLUTIONS_FILE, Solved)


class Chat(FrozenModel):
    """A row of the training set."""

    messages: tuple[ChatMessage, ...]
