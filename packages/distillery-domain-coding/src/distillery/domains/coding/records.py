"""The records of the coding eval set (ADR-0042, ADR-0049, ADR-0054, ADR-0055).

A ``Problem`` is what the set publishes; a ``Candidate`` is a problem as ``collect`` read it,
and ``generate`` and ``agree`` added to, with what ``filter`` needs to check and calibrate it.
Tests are kept apart from both, one file per problem, since they make up nearly all of the
set's size.
"""

from datetime import date
from enum import StrEnum
from typing import Annotated, ClassVar, Final, Literal

from pydantic import Field

from distillery.core.api import FrozenModel


class TestKind(StrEnum):
    """Where a problem's tests come from, which its scores are reported by."""

    OFFICIAL = "official"
    GENERATED = "generated"


class Test(FrozenModel):
    """One test: the program's standard input and the answer the judge compares against.
    ``__test__`` tells pytest that this is not a test class."""

    __test__: ClassVar[bool] = False
    name: str = Field(min_length=1)
    input: str
    answer: str


class DefaultJudge(FrozenModel):
    """The ICPC default output validator: the output's tokens against the answer's, numbers
    within a tolerance when one is set."""

    kind: Literal["default"] = "default"
    case_sensitive: bool = False
    space_change_sensitive: bool = False
    float_absolute_tolerance: float | None = Field(default=None, ge=0)
    float_relative_tolerance: float | None = Field(default=None, ge=0)


class ValidatorJudge(FrozenModel):
    """A problem's own output validator: C++ sources compiled in the sandbox, run as
    ``validator input answer feedback_dir arguments... < output``."""

    kind: Literal["validator"] = "validator"
    sources: dict[str, str] = Field(min_length=1)
    """The validator's files by name relative to its directory, headers included."""
    arguments: tuple[str, ...] = ()


type Judge = Annotated[DefaultJudge | ValidatorJudge, Field(discriminator="kind")]


MIN_SOLUTIONS: Final = 2
"""The fewest independent solutions generated tests are made with: two must agree (ADR-0042)."""


class Language(StrEnum):
    """A language teachers write solutions in."""

    PYTHON = "python"
    CPP = "cpp"


class Program(FrozenModel):
    """A program's source in its language."""

    language: Language
    source: str


class Solution(Program):
    """A solution a teacher wrote."""

    model: str


class Generation(FrozenModel):
    """What teachers wrote to make a problem's tests (ADR-0054): a Python generator, run as
    ``gen.py <index> <seed>``, that prints an input; a Python input validator that exits 0 on
    an input that meets the statement's constraints; and independent solutions, whose answers
    must agree."""

    generator: str
    input_validator: str
    solutions: tuple[Solution, ...] = Field(min_length=MIN_SOLUTIONS)


class ProblemBase(FrozenModel):
    """What a problem holds from its source onwards."""

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    """``<source>-<contest>-<problem>``, unique across the set."""
    source: str
    contest: str
    name: str
    date: date
    """When the contest that first used the problem started."""
    difficulty: str
    statement: str
    """Markdown, samples included."""
    figure: bool
    """The statement had a figure, which it now describes only by its caption (ADR-0049)."""
    tests: TestKind
    judge: Judge
    memory_bytes: int = Field(gt=0)
    license: str
    credits: str


class Problem(ProblemBase):
    """One problem of the set."""

    time_seconds: float = Field(gt=0)
    """The time limit of a Python answer per test (ADR-0042, ADR-0049)."""
    reference_checked: bool
    """A Python solution of the source passed every test within ``time_seconds``."""


class Candidate(ProblemBase):
    """A problem as ``collect`` read it, with what ``filter`` needs to set its Python time
    limit and check it."""

    source_time_seconds: float | None = Field(gt=0)
    """The source's time limit, set for the languages it was judged in; ``None`` when the
    source derives it from its accepted solutions' run times."""
    time_multiplier: float = Field(gt=0)
    """How far the slowest accepted solution may be from the limit, when the source states
    none (the ICPC package format's ``ac_to_time_limit``)."""
    references: tuple[str, ...]
    """The source's accepted Python solutions; for generated tests, the Python solutions
    teachers wrote that ``agree`` kept as voters."""
    generation: Generation | None = None
    """What ``generate`` had teachers write to make the tests of a problem whose source
    publishes none; ``None`` until then, and for a problem with official tests."""


class Exclusion(FrozenModel):
    """A problem left out of the set, and why (ADR-0042)."""

    id: str
    reason: str


type Collected = tuple[Candidate, list[Test]] | Exclusion
"""A problem as its source reads it: a candidate with its tests, or why it is left out."""
