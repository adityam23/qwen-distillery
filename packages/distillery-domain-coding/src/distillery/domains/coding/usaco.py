"""USACO problems, with their official tests (ADR-0058).

USACO's site has no index of its contests, so the source names each contest by its results
page, such as ``season26open``, and the day it started. A results page lists each division's
problems, each with its page and its test data, a zip of numbered inputs and answers. A
contest that started on or before the release is excluded whole, without being fetched.

A problem's page states its statement, its input and output formats, its samples and, in a
note, a time or memory limit other than the default 2 seconds and 256 MB. The statement keeps
its sections, without its samples and that note, and what follows a sample, which explains it,
becomes the sample's note. Its tests are its test data, all of which an answer must pass. Its
difficulty is its division's: Bronze easy, Silver medium, Gold medium-hard, and Platinum, or a
contest of one division such as the US Open, hard. Interactive problems are excluded, as are
problems that accept any of several answers, since USACO publishes no checkers.
"""

import dataclasses
import functools
import html
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final, Literal
from urllib.parse import urljoin

from pydantic import Field

from distillery.core.api import FrozenModel
from distillery.domains.coding.contest_sites import (
    Page,
    RefusedError,
    accepts_any_answer,
    excluding,
    is_interactive,
    published_tests,
    sample_tests,
    span_contents,
    stated_judge,
)
from distillery.domains.coding.files import FormatError, extract
from distillery.domains.coding.records import Collected, Exclusion
from distillery.domains.coding.statement import parse, render
from distillery.domains.coding.web import Fetching, Site

SOURCE: Final = "usaco"
SITE: Final = "https://usaco.org/"

LICENSE: Final = "USACO statement and tests, for evaluation, with credit to USACO"

DIFFICULTIES: Final = {"Bronze": "easy", "Silver": "medium", "Gold": "medium-hard"}
"""The difficulty of each division's problems; Platinum's, and a single division's, are
``hard``."""
TIME_SECONDS: Final = 2.0
MEMORY_BYTES: Final = 256 * 2**20
ANY_ANSWER: Final = "accepts any of several answers, and the source publishes no checker"

_STATEMENT: Final = '<span id="probtext-text" class="mathjax">'
_CREDITS: Final = "Problem credits:"
_DIVISION: Final = re.compile(r"<h2>(?:<img[^>]*>)?\s*(USACO [^<]*?)\s*</h2>")
_PROBLEM: Final = re.compile(
    r"<b>([^<]+)</b><br/>\s*<a href='(index\.php\?page=viewproblem2&cpid=(\d+))'>View problem</a>"
    r"[^\n]*?<a href='([^']+\.zip)'>Test data</a>"
)
_SAMPLE: Final = re.compile(
    r"<h4>SAMPLE INPUT:</h4>\s*<pre class='in'>(.*?)</pre>\s*"
    r"<h4>SAMPLE OUTPUT:</h4>\s*<pre class='out'>(.*?)</pre>",
    re.DOTALL,
)
_SECTION: Final = re.compile(r"<h4>([A-Z ]+?)(?: \([^)]*\))?:</h4>")
_LIMIT_NOTE: Final = re.compile(r"<p><strong>\*\*Note:(.*?)\*\*</strong>", re.DOTALL)
_TIME: Final = re.compile(r"time limit for this problem is (\d+(?:\.\d+)?)s")
_MEMORY: Final = re.compile(r"memory limit for this problem is (\d+) ?MB")
_OUTPUT: Final = re.compile(r"<div class='prob-out-spec'>(.*?)</div>", re.DOTALL)
_DIV: Final = re.compile(r"</?div\b[^>]*>")
_TAG: Final = re.compile(r"<[^>]+>")
_TEST: Final = re.compile(r"^(\d+)\.in$")


class UsacoContest(FrozenModel):
    """A USACO contest: its results page and the day it started."""

    page: str = Field(pattern=r"^[a-z0-9]+$")
    """The results page's name on usaco.org, such as ``season26open``."""
    date: date


class UsacoSource(FrozenModel):
    """The USACO contests ``contests``."""

    kind: Literal["usaco"] = "usaco"
    contests: tuple[UsacoContest, ...] = Field(min_length=1)

    @property
    def name(self) -> str:
        """The source's name, unique among a stage's sources."""
        return SOURCE

    def collect(self, fetching: Fetching) -> Iterator[Collected]:
        """Each problem of the contests that started after the release, and an exclusion for
        each contest that did not. Raises ``SourceError`` or ``FormatError`` when a results
        page cannot be read."""
        site = fetching.site(SITE)
        for contest in self.contests:
            if contest.date <= fetching.released_after:
                reason = f"contest started on {contest.date}, not after {fetching.released_after}"
                yield Exclusion(id=f"{SOURCE}-{contest.page}", reason=reason)
                continue
            results = site.get(_page_url(contest.page)).text
            for problem in listed_problems(results):
                directory = fetching.directory / problem.cpid
                read = functools.partial(_candidate, site, contest, problem, directory)
                yield excluding(problem.id, read)


@dataclass(frozen=True)
class Listed:
    """A problem as a results page lists it."""

    division: str
    """The heading of its division, such as ``USACO 2026 Third Contest, Bronze``."""
    position: int
    name: str
    cpid: str
    page: str
    tests: str
    """Its test data's URL."""

    @property
    def id(self) -> str:
        return f"{SOURCE}-{self.cpid}"

    @property
    def difficulty(self) -> str:
        level = self.division.rpartition(", ")[2]
        return DIFFICULTIES.get(level, "hard")


def listed_problems(results: str) -> list[Listed]:
    """The problems the results page ``results`` lists, division by division. Raises
    ``FormatError`` when it lists none."""
    listed: list[Listed] = []
    for heading, end in _until_next(list(_DIVISION.finditer(results)), len(results)):
        problems = _PROBLEM.finditer(results, heading.end(), end)
        listed.extend(
            Listed(
                division=html.unescape(heading[1]),
                position=position,
                name=html.unescape(problem[1]).strip(),
                cpid=problem[3],
                page=urljoin(SITE, html.unescape(problem[2])),
                tests=urljoin(SITE, problem[4]),
            )
            for position, problem in enumerate(problems, start=1)
        )
    if not listed:
        raise FormatError("the results page lists no problems")
    return listed


def read_page(page: str, title: str) -> Page:
    """The problem ``title`` as its page ``page`` states it, without its tests. Raises
    ``FormatError``, or ``RefusedError`` for a problem the set does not take."""
    body = span_contents(page, _STATEMENT, "statement").split(_CREDITS, 1)[0]
    notes = " ".join(note[1] for note in _LIMIT_NOTE.finditer(body))
    time = _TIME.search(notes)
    memory = _MEMORY.search(notes)
    body = _LIMIT_NOTE.sub("", body)
    output = _OUTPUT.search(body)
    samples = sample_tests(
        *([_pre(sample[part]) for sample in _SAMPLE.finditer(body)] for part in (1, 2))
    )
    document = parse(_sections(body), "html+tex_math_dollars")
    statement = render(document, title=title, samples=samples)
    if is_interactive(statement.markdown):
        raise RefusedError("interactive problem")
    if accepts_any_answer(statement.markdown):
        raise RefusedError(ANY_ANSWER)
    return Page(
        statement=statement,
        samples=samples,
        time_seconds=TIME_SECONDS if time is None else float(time[1]),
        memory_bytes=MEMORY_BYTES if memory is None else int(memory[1]) * 2**20,
        judge=stated_judge("" if output is None else _TAG.sub(" ", output[1])),
    )


def _page_url(page: str) -> str:
    return f"{SITE}index.php?page={page}"


def _candidate(site: Site, contest: UsacoContest, problem: Listed, directory: Path) -> Collected:
    page = read_page(site.get(problem.page).text, problem.name)
    directory.mkdir(parents=True)
    archive = directory / "tests.zip"
    site.download(problem.tests, archive)
    extract(archive, directory / "tests")
    tests = published_tests(directory / "tests", _named)
    return dataclasses.replace(page, tests=tuple(tests)).candidate(
        problem_id=problem.id,
        source=SOURCE,
        contest=contest.page,
        name=problem.name,
        started=contest.date,
        difficulty=problem.difficulty,
        licence=LICENSE,
        credit=f"{problem.division}, problem {problem.position}: {problem.page}",
    )


def _named(file: str) -> tuple[str, str] | None:
    """A test's name and its answer file's, when ``file`` is its input."""
    found = _TEST.match(file)
    return None if found is None else (f"secret/{found[1]}", f"{found[1]}.out")


def _pre(text: str) -> str:
    """A sample's text, without the newline that opens its ``pre`` element."""
    return html.unescape(text).removeprefix("\n")


def _sections(body: str) -> str:
    """The statement's HTML with its section headings as level 1 headings, without its samples,
    and with what follows each sample, up to the next heading or sample, as the sample's note at
    the end."""
    body = _DIV.sub("", body)
    samples = list(_SAMPLE.finditer(body))
    kept = [_headings(body[: samples[0].start()] if samples else body)]
    notes: list[str] = []
    for number, (sample, end) in enumerate(_until_next(samples, len(body)), start=1):
        note, heading, rest = _headings(body[sample.end() : end]).partition("<h1>")
        if _TAG.sub("", note).strip():
            notes.append(f"<p><strong>Sample {number}:</strong></p>{note}")
        kept.append(heading + rest)
    if notes:
        kept.append("<h1>Note</h1>" + "".join(notes))
    return "".join(kept)


def _headings(part: str) -> str:
    """``part`` with each section heading, such as ``INPUT FORMAT``, as a level 1 heading."""
    return _SECTION.sub(lambda heading: f"<h1>{heading[1].capitalize()}</h1>", part)


def _until_next(matches: Sequence[re.Match[str]], end: int) -> Iterator[tuple[re.Match[str], int]]:
    """Each of ``matches`` with where the next one starts, or ``end`` for the last."""
    for match, following in zip(matches, [*matches[1:], None], strict=True):
        yield match, end if following is None else following.start()
