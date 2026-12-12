"""What the contest sites share: Codeforces, AtCoder, CodeChef and LeetCode, which publish
statements and samples but no tests, and COCI and USACO, which publish their tests too
(ADR-0052, ADR-0056, ADR-0057, ADR-0058).

A site's problem is read into a ``Page``, which becomes a candidate. When the site publishes its
tests, they are the candidate's official tests, after its samples; when it does not, the tests
are generated, with the samples as the only tests until then. Its difficulty is the band its
rating or score falls in, and its judge the default one, with the float tolerance its output
section states. A problem that cannot be fetched or read, or that the set does not take, is
excluded with the reason.
"""

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final

from distillery.domains.coding.files import FormatError, read_text
from distillery.domains.coding.records import (
    Call,
    Candidate,
    Collected,
    DefaultJudge,
    Exclusion,
    Program,
    Test,
    TestKind,
)
from distillery.domains.coding.statement import Statement
from distillery.domains.coding.web import SourceError

type Bands = tuple[tuple[int, str], ...]
"""The difficulty of a problem rated or scored at most each value; a higher one is ``hard``."""

_ERROR: Final = re.compile(r"(absolute|relative)(?:\s+or\s+(absolute|relative))?\s+error")
_POWER: Final = re.compile(r"10\s*\^\s*\{?\s*-\s*(\d+)\s*\}?")
_INTERACTIVE: Final = re.compile(r"\binteractive (?:problem|task)\b", re.IGNORECASE)
_ANY_ANSWER: Final = re.compile(
    r"\b(?:multiple|several|many|more than one)\s+(?:possible\s+|valid\s+|correct\s+)?"
    r"(?:solutions?|answers?)\b[^.]*?\b(?:output|print|write)\s+any\b",
    re.IGNORECASE,
)
_SPAN: Final = re.compile(r"<(/?)span\b")
_NUMBER: Final = re.compile(r"(\d+)")


class RefusedError(Exception):
    """A problem the set does not take, such as an interactive one; the message says why."""


@dataclass(frozen=True)
class Unread:
    """The problem ``id``, which ``fetch`` reads from its site, fetched only when a stage reads
    it, so that a stage that resumes fetches no problem it has already read."""

    id: str
    fetch: Callable[[], Collected]

    def read(self) -> Collected:
        """What ``fetch`` collects, or the problem excluded with the reason it gives by raising
        ``RefusedError``, ``SourceError`` or ``FormatError``."""
        try:
            return self.fetch()
        except (RefusedError, SourceError, FormatError) as error:
            return Exclusion(id=self.id, reason=str(error))


type Found = Collected | Unread
"""What a source finds: a problem read already, or one to read."""


@dataclass(frozen=True)
class Page:
    """What a site states about a problem."""

    statement: Statement
    samples: list[Test]
    time_seconds: float | None
    """``None`` when the site states none."""
    memory_bytes: int
    judge: DefaultJudge
    time_multiplier: float = 1.0
    """How far the slowest reference may be from the limit, when the site states none."""
    call: Call | None = None
    references: tuple[Program, ...] = ()
    tests: tuple[Test, ...] = ()
    """The tests the site publishes, which make the candidate's tests official; none when they
    are to be generated."""

    def candidate(
        self,
        *,
        problem_id: str,
        source: str,
        contest: str,
        name: str,
        started: date,
        difficulty: str,
        licence: str,
        credit: str,
    ) -> Collected:
        """The problem as a candidate with its samples and the site's tests, which are official,
        or, when the site publishes none, with its samples only, as tests to be generated. A
        problem with official tests that accepts any of several answers needs a checker, since
        no site publishes one."""
        candidate = Candidate(
            id=problem_id,
            source=source,
            contest=contest,
            name=name,
            date=started,
            difficulty=difficulty,
            statement=self.statement.markdown,
            figure=self.statement.figure,
            tests=TestKind.OFFICIAL if self.tests else TestKind.GENERATED,
            judge=self.judge,
            memory_bytes=self.memory_bytes,
            license=licence,
            credits=credit,
            source_time_seconds=self.time_seconds,
            time_multiplier=self.time_multiplier,
            references=self.references,
            call=self.call,
            needs_checker=bool(self.tests) and accepts_any_answer(self.statement.markdown),
        )
        return candidate, [*self.samples, *self.tests]


def difficulty(value: float, bands: Bands) -> str:
    """The difficulty of a problem rated or scored ``value``."""
    return next((name for highest, name in bands if value <= highest), "hard")


def stated_judge(output: str) -> DefaultJudge:
    """The default judge, with the float tolerance the output section ``output`` states as a
    power of ten. Raises ``FormatError`` when it states one otherwise."""
    error = _ERROR.search(output.lower())
    if error is None:
        return DefaultJudge()
    power = _POWER.search(output)
    if power is None:
        raise FormatError("states a float tolerance that is not a power of ten")
    tolerance = math.pow(10, -int(power[1]))
    kinds = {error[1], error[2]}
    return DefaultJudge(
        float_absolute_tolerance=tolerance if "absolute" in kinds else None,
        float_relative_tolerance=tolerance if "relative" in kinds else None,
    )


def is_interactive(statement: str) -> bool:
    """Whether ``statement`` says its problem is interactive."""
    return _INTERACTIVE.search(statement) is not None


def accepts_any_answer(statement: str) -> bool:
    """Whether ``statement`` says any of several answers is accepted."""
    return _ANY_ANSWER.search(statement) is not None


def span_contents(html: str, opening: str, what: str) -> str:
    """What the span that opens with the tag ``opening`` in ``html`` holds: ``what``, such as
    the statement. Raises ``FormatError`` when ``html`` has no such span, or it does not
    end."""
    start = html.find(opening)
    if start < 0:
        raise FormatError(f"no {what}")
    start += len(opening)
    depth = 1
    for tag in _SPAN.finditer(html, start):
        depth += -1 if tag[1] else 1
        if depth == 0:
            return html[start : tag.start()]
    raise FormatError(f"the {what} does not end")


def sample_tests(inputs: Sequence[str], outputs: Sequence[str]) -> list[Test]:
    """The samples with these inputs and outputs, in turn, each ending in one newline. Raises
    ``FormatError`` when there are none, or not as many outputs as inputs."""
    if not inputs or len(inputs) != len(outputs):
        raise FormatError(f"{len(inputs)} sample inputs and {len(outputs)} outputs")
    return [
        Test(
            name=f"sample/{number}",
            input=given.rstrip("\n") + "\n",
            answer=answer.rstrip("\n") + "\n",
        )
        for number, (given, answer) in enumerate(zip(inputs, outputs, strict=True), start=1)
    ]


def published_tests(directory: Path, named: Callable[[str], tuple[str, str] | None]) -> list[Test]:
    """The tests in the test data ``directory``, in the natural order of their names. ``named``
    gives a file's test name and the name of its answer file, or ``None`` when the file is not a
    test's input. Raises ``FormatError`` when the directory holds no tests, or a test has no
    answer."""
    if not directory.is_dir():
        raise FormatError("no test data for the problem")
    tests: list[Test] = []
    for given in directory.iterdir():
        found = named(given.name)
        if found is not None:
            name, answer = found
            tests.append(
                Test(name=name, input=read_text(given), answer=read_text(directory / answer))
            )
    if not tests:
        raise FormatError("no tests in the problem's test data")
    return sorted(tests, key=lambda test: _natural(test.name))


def _natural(name: str) -> list[tuple[int, str]]:
    """``name`` ordered as its numbers count, so that ``2`` comes before ``10``."""
    return [(int(part), "") if part.isdigit() else (-1, part) for part in _NUMBER.split(name)]
