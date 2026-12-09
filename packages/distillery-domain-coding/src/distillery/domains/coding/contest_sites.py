"""What the sites that publish statements and samples but no tests share: Codeforces, AtCoder,
CodeChef and LeetCode (ADR-0052, ADR-0056, ADR-0057).

A site's problem is read into a ``Page``, which becomes a candidate whose tests are generated,
with its samples as its only tests until then. Its difficulty is the band its rating or score
falls in, and its judge the default one, with the float tolerance its output section states. A
problem that cannot be fetched or read, or that the set does not take, is excluded with the
reason.
"""

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from distillery.domains.coding.files import FormatError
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


class RefusedError(Exception):
    """A problem the set does not take, such as an interactive one; the message says why."""


def excluding(problem_id: str, read: Callable[[], Collected]) -> Collected:
    """What ``read`` collects for the problem ``problem_id``, or the problem excluded with the
    reason it gives by raising ``RefusedError``, ``SourceError`` or ``FormatError``."""
    try:
        return read()
    except (RefusedError, SourceError, FormatError) as error:
        return Exclusion(id=problem_id, reason=str(error))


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
        """The problem as a candidate whose tests are generated, with its samples."""
        candidate = Candidate(
            id=problem_id,
            source=source,
            contest=contest,
            name=name,
            date=started,
            difficulty=difficulty,
            statement=self.statement.markdown,
            figure=self.statement.figure,
            tests=TestKind.GENERATED,
            judge=self.judge,
            memory_bytes=self.memory_bytes,
            license=licence,
            credits=credit,
            source_time_seconds=self.time_seconds,
            time_multiplier=self.time_multiplier,
            references=self.references,
            call=self.call,
        )
        return candidate, self.samples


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
