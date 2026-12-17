"""CodeChef problems, whose tests are generated (ADR-0042, ADR-0056).

CodeChef's API lists its past contests, newest first, a page at a time. A contest split into
divisions lists its problems in each division's contest, and a problem two divisions share is
read once. Each problem of a contest that started after the release is read from the API: the
statement and its parts, the time limit, the difficulty rating, the samples and the float
tolerance the output format states, if any. Requests are ``REQUEST_SECONDS`` apart
(``distillery.domains.coding.web``).

Contests such as the weekly DSA challenges reuse old problems, so a problem CodeChef added on or
before the release is excluded, whatever contest uses it. So are interactive problems, those
without a difficulty rating yet, and those the API does not serve. The API refuses the problems of
restricted contests, such as placement practice, with ``403``; they are excluded as not public.
The API does not state the
memory limit, which is CodeChef's usual one. CodeChef's ``robots.txt`` disallows its problem
pages, so each problem's licence says it is for evaluation only.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime
from http import HTTPStatus
from typing import Final, Literal, cast

from pydantic import BaseModel, Field, field_validator

from distillery.core.api import FrozenModel
from distillery.domains.coding.codeforces import DIFFICULTIES
from distillery.domains.coding.contest_sites import (
    Found,
    Page,
    RefusedError,
    Unread,
    difficulty,
    is_interactive,
    sample_tests,
    stated_judge,
)
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.records import Collected
from distillery.domains.coding.statement import parse, render
from distillery.domains.coding.web import Fetching, Site, SourceError

SOURCE: Final = "codechef"
SITE: Final = "https://www.codechef.com"
API: Final = f"{SITE}/api"

MEMORY_BYTES: Final = 1536 * 2**20
"""CodeChef's memory limit, which its API does not state."""

LICENSE: Final = (
    "CodeChef statement, for evaluation only: codechef.com's robots.txt disallows its problem pages"
)


class CodeChefSource(FrozenModel):
    """Every CodeChef contest."""

    kind: Literal["codechef"] = "codechef"

    @property
    def name(self) -> str:
        """The source's name, unique among a stage's sources."""
        return SOURCE

    def collect(self, fetching: Fetching) -> Iterator[Found]:
        """Each problem first used by a contest that started after the release, and added
        after it. Raises ``SourceError`` or ``FormatError`` when the contests cannot be read."""
        site = fetching.site(SITE)
        released_after = fetching.released_after
        seen: set[str] = set()
        for listed in reversed(_contests(site, released_after)):
            for division, code in _problems(site, listed.contest_code):
                if code not in seen:
                    seen.add(code)
                    yield _read(site, listed, division, code, released_after)


class _Listed(BaseModel):
    contest_code: str
    contest_name: str
    contest_start_date_iso: datetime

    @property
    def started(self) -> date:
        return self.contest_start_date_iso.astimezone(UTC).date()


class _ContestList(BaseModel):
    contests: list[_Listed] = []


class _Code(BaseModel):
    code: str


class _Child(BaseModel):
    contest_code: str


class _Contest(BaseModel):
    problems: list[_Code] = []
    child_contests: list[_Child] = []

    @field_validator("problems", "child_contests", mode="before")
    @classmethod
    def _values(cls, value: object) -> object:
        """The API gives an empty list, or an object whose values are the items."""
        return list(cast(dict[str, object], value).values()) if isinstance(value, dict) else value


class _Sample(BaseModel):
    input: str
    output: str
    explanation: str = ""
    deleted: bool = Field(default=False, alias="isDeleted")


class _Components(BaseModel):
    statement: str
    input_format: str = Field(default="", alias="inputFormat")
    input_format_shown: bool = Field(default=True, alias="inputFormatState")
    output_format: str = Field(default="", alias="outputFormat")
    output_format_shown: bool = Field(default=True, alias="outputFormatState")
    constraints: str = ""
    constraints_shown: bool = Field(default=True, alias="constraintsState")
    subtasks: str = ""
    subtasks_shown: bool = Field(default=False, alias="subtasksState")
    samples: list[_Sample] = Field(default=[], alias="sampleTestCases")


class _Problem(BaseModel):
    problem_name: str
    date_added: str
    max_timelimit: float
    difficulty_rating: int = 0
    user_tags: list[str] = []
    computed_tags: list[str] = []
    components: _Components | None = Field(default=None, alias="problemComponents")

    @property
    def added(self) -> date:
        """When CodeChef added the problem, which it gives as ``day-month-year``."""
        try:
            return datetime.strptime(self.date_added, "%d-%m-%Y").date()
        except ValueError:
            raise FormatError(f"date added {self.date_added!r} is not understood") from None


def _contests(site: Site, released_after: date) -> list[_Listed]:
    """The past contests that started after ``released_after``, newest first."""
    contests: list[_Listed] = []
    while True:
        params = {"sort_by": "START", "sorting_order": "desc", "offset": str(len(contests))}
        page = site.read(f"{API}/list/contests/past", _ContestList, {**params, "mode": "all"})
        contests.extend(page.contests)
        if not page.contests or page.contests[-1].started <= released_after:
            return [contest for contest in contests if contest.started > released_after]


def _problems(site: Site, code: str) -> list[tuple[str, str]]:
    """The problem codes the contest ``code`` uses, each with the contest that lists it: the
    contest itself, or each of its divisions."""
    contest = site.read(f"{API}/contests/{code}", _Contest)
    found = [(code, problem.code) for problem in contest.problems]
    for child in contest.child_contests:
        listed = site.read(f"{API}/contests/{child.contest_code}", _Contest)
        found.extend((child.contest_code, problem.code) for problem in listed.problems)
    return found


def _read(site: Site, contest: _Listed, division: str, code: str, released_after: date) -> Unread:
    problem_id = f"{SOURCE}-{contest.contest_code}-{code}".lower()
    return Unread(
        problem_id,
        lambda: _candidate(site, contest, division, code, released_after, problem_id),
    )


def _candidate(
    site: Site, contest: _Listed, division: str, code: str, released_after: date, problem_id: str
) -> Collected:
    try:
        problem = site.read(f"{API}/contests/{division}/problems/{code}", _Problem)
    except SourceError as error:
        if error.status == HTTPStatus.FORBIDDEN:
            raise RefusedError("not public: CodeChef refuses it to visitors") from None
        raise
    _check(problem, released_after)
    page = _page(problem)
    return page.candidate(
        problem_id=problem_id,
        source=SOURCE,
        contest=contest.contest_code,
        name=problem.problem_name,
        started=contest.started,
        difficulty=difficulty(problem.difficulty_rating, DIFFICULTIES),
        licence=LICENSE,
        credit=f"{contest.contest_name}, problem {code}: {SITE}/problems/{code}",
    )


def _check(problem: _Problem, released_after: date) -> None:
    """Raises ``RefusedError`` when the set does not take the problem."""
    if problem.added <= released_after:
        raise RefusedError(f"added on {problem.added}, not after {released_after}")
    tags = {tag.lower() for tag in (*problem.user_tags, *problem.computed_tags)}
    parts = problem.components
    stated = (parts.statement, parts.input_format, parts.output_format) if parts else ()
    if "interactive" in tags or is_interactive("\n".join(stated)):
        raise RefusedError("interactive problem")
    if problem.difficulty_rating <= 0:
        raise RefusedError("no difficulty rating yet")


def _page(problem: _Problem) -> Page:
    parts = problem.components
    if parts is None:
        raise FormatError("the API gives no statement parts")
    shown = [sample for sample in parts.samples if not sample.deleted]
    tests = sample_tests([s.input for s in shown], [s.output for s in shown])
    sections = [
        ("Input", parts.input_format, parts.input_format_shown),
        ("Output", parts.output_format, parts.output_format_shown),
        ("Constraints", parts.constraints, parts.constraints_shown),
        ("Subtasks", parts.subtasks, parts.subtasks_shown),
    ]
    markdown = [parts.statement]
    markdown.extend(f"# {heading}\n\n{body}" for heading, body, show in sections if show and body)
    notes = [
        f"**Sample {number}:**\n\n{sample.explanation}"
        for number, sample in enumerate(shown, start=1)
        if sample.explanation.strip()
    ]
    if notes:
        markdown.append("# Note\n\n" + "\n\n".join(notes))
    document = parse("\n\n".join(markdown), "commonmark_x")
    return Page(
        statement=render(document, title=problem.problem_name, samples=tests),
        samples=tests,
        time_seconds=problem.max_timelimit,
        memory_bytes=MEMORY_BYTES,
        judge=stated_judge(parts.output_format),
    )
