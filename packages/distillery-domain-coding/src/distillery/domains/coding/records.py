"""The records of the coding eval set (ADR-0042, ADR-0049, ADR-0054, ADR-0055, ADR-0057).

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
    written_by: str | None = None
    """The teacher model that wrote the validator, as a checker; ``None`` for the source's."""


class CheckerJudge(FrozenModel):
    """A Python checker, as the ``open-r1/codeforces`` dataset publishes them (ADR-0070): run in
    the sandbox as ``checker.py input answer output``, it prints ``1`` or ``100`` for a right
    output."""

    kind: Literal["checker"] = "checker"
    source: str = Field(min_length=1)


type Judge = Annotated[DefaultJudge | ValidatorJudge | CheckerJudge, Field(discriminator="kind")]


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


def python(source: str) -> Program:
    """The Python program ``source``."""
    return Program(language=Language.PYTHON, source=source)


class Solution(Program):
    """A solution a teacher wrote."""

    model: str


class Parameter(FrozenModel):
    """A parameter of a method a function-call problem's solution has."""

    name: str = Field(pattern=r"^[A-Za-z_]\w*$")
    type: str
    """Its type: ``int``, ``long``, ``double``, ``bool``, ``char``, ``string``, ``TreeNode``,
    ``ListNode``, or ``list[T]`` of one of those."""


class Method(FrozenModel):
    """A method a function-call problem's solution has."""

    name: str = Field(pattern=r"^[A-Za-z_]\w*$")
    parameters: tuple[Parameter, ...]
    returns: str
    """Its return type, as a parameter's type, or ``void``."""


class Call(FrozenModel):
    """How a function-call problem's solution is called, as LeetCode calls it (ADR-0057).

    A test's input is LeetCode's: each argument of the one method of ``Solution`` as a line of
    JSON or, for a design problem, a line naming the calls, the constructor first, and a line
    with each call's arguments. Its answer is the return value, or the list of each call's,
    written as ``distillery.domains.coding.harness`` writes values."""

    class_name: str = Field(pattern=r"^[A-Za-z_]\w*$")
    constructor: tuple[Parameter, ...] | None
    """The parameters of a design problem's constructor; ``None`` for a ``Solution``."""
    methods: tuple[Method, ...] = Field(min_length=1)
    """The methods tests call; a ``Solution`` has one."""
    starters: dict[Language, str]
    """The code a solution starts from, in each language."""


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
    call: Call | None = None
    """How a solution is called, for a function-call problem; ``None`` for a program that
    reads standard input and writes standard output."""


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
    references: tuple[Program, ...]
    """The source's accepted solutions, which vote in ``agree`` when the tests are generated;
    after ``agree``, its Python voters. ``filter`` runs the Python ones."""
    generation: Generation | None = None
    """What ``generate`` had teachers write to make the tests of a problem whose source
    publishes none; ``None`` until then, and for a problem with official tests."""
    needs_checker: bool = False
    """The problem has official tests and accepts any of several answers, but its source
    publishes no checker (ADR-0059): ``generate`` has teachers write ``checkers``, and ``agree``
    makes the first that accepts every official answer its judge."""
    checkers: tuple[ValidatorJudge, ...] = ()
    """The checkers teachers wrote for a problem that needs one, in the order they are tried."""

    @property
    def needs_teachers(self) -> bool:
        """Whether teachers write something for the problem: its tests, or its checker."""
        return self.tests is TestKind.GENERATED or self.needs_checker


class Exclusion(FrozenModel):
    """A problem left out of the set, and why (ADR-0042)."""

    id: str
    reason: str


type Collected = tuple[Candidate, list[Test]] | Exclusion
"""A problem as its source reads it: a candidate with its tests, or why it is left out."""
