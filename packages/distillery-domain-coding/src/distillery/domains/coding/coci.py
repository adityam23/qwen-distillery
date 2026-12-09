"""COCI tasks, with their official tests (ADR-0058).

COCI's front page lists the contests of its current season and links an archive page for each
earlier season, which lists that season's contests the same way: each with the day it was held
and links to its tasks, as one PDF, its test data, as a zip with a directory per task, and its
solutions, as a zip with a file per task. Seasons are read newest first, until one has a contest
held on or before the release. A contest that publishes no tasks or no test data yet is
excluded.

Each page of the tasks PDF after the first has a header naming the task and its time limit,
memory limit and score, and a footer with the page's number. A task's statement is its pages
without them: its examples, which sit side by side, give way to the samples the test data holds,
and their clarifications follow as notes. Its tests are the rest of its test data, all of which
an answer must pass, and its reference is its Python solution, if it has one. Its difficulty is
its position in its contest. Interactive tasks are excluded, as are tasks that accept any of
several answers, since COCI publishes no checkers. COCI's ``robots.txt`` signals that its pages
are not for training, so each task's licence says it is for evaluation only.
"""

import functools
import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import dropwhile
from pathlib import Path
from typing import Final, Literal
from urllib.parse import urljoin

from distillery.core.api import FrozenModel
from distillery.domains.coding.contest_sites import (
    Page,
    RefusedError,
    accepts_any_answer,
    excluding,
    is_interactive,
    published_tests,
    stated_judge,
)
from distillery.domains.coding.files import FormatError, extract, read_text
from distillery.domains.coding.pdf import Item, Line, markdown, read
from distillery.domains.coding.records import Collected, Exclusion, python
from distillery.domains.coding.statement import parse, render
from distillery.domains.coding.web import Fetching, Site, SourceError

SOURCE: Final = "coci"
SITE: Final = "https://hsin.hr/coci/"

LICENSE: Final = (
    "COCI statement and tests, for evaluation only: hsin.hr's robots.txt signals ai-train=no"
)

DIFFICULTIES: Final = ("easy", "medium", "medium-hard")
"""The difficulty of a contest's first, second and third task; later ones are ``hard``."""

ANY_ANSWER: Final = "accepts any of several answers, and the source publishes no checker"

_SEASON: Final = re.compile(r"COCI (\d{4})/(\d{4})")
_ARCHIVE: Final = re.compile(r'href="(archive/(\d{4})_(\d{4})/)"')
_CELL: Final = re.compile(r"<td\b(.*?)</td>", re.DOTALL)
_CONTEST: Final = re.compile(r"CONTEST #(\d+)|CROATIAN OLYMPIAD IN INFORMATICS")
_DAY: Final = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})\.")
_LINK: Final = re.compile(r'<a href="([^"]+)"><strong>(Tasks|Test data|Solutions)</strong></a>')
_LIMITS: Final = re.compile(r"(\d+(?:\.\d+)?) seconds? / (\d+) MiB")
_TASK: Final = re.compile(r"\bTask (\S.*)$")
_FOOTER: Final = re.compile(r"^\d+ of \d+$")
_TEST: Final = re.compile(r"^[^.]+\.(dummy\.)?in\.(\w+)$")
_OUTPUT: Final = re.compile(r"^# Output\n(.*?)(?=^# |\Z)", re.DOTALL | re.MULTILINE)


class CociSource(FrozenModel):
    """Every COCI contest."""

    kind: Literal["coci"] = "coci"

    @property
    def name(self) -> str:
        """The source's name, unique among a stage's sources."""
        return SOURCE

    def collect(self, fetching: Fetching) -> Iterator[Collected]:
        """Each task of a contest held after the release. Raises ``SourceError`` or
        ``FormatError`` when the season pages cannot be read."""
        site = fetching.site(SITE)
        for contest in _contests(site, fetching.released_after):
            yield from _collect_contest(site, contest, fetching.directory / contest.id)


@dataclass(frozen=True)
class _Contest:
    season: str
    """Such as ``2025_2026``."""
    code: str
    """``contest<n>``, or ``coi`` for the Croatian olympiad."""
    title: str
    held: date
    links: dict[str, str]
    """The contest's files by what the season page calls them, such as ``Tasks``."""

    @property
    def id(self) -> str:
        return f"{SOURCE}-{self.season}-{self.code}"


@dataclass(frozen=True)
class Task:
    """A task as the tasks PDF states it: its name, its limits and its statement's lines."""

    name: str
    time_seconds: float
    memory_bytes: int
    items: list[Item]


def _contests(site: Site, released_after: date) -> list[_Contest]:
    """The contests held after ``released_after``, oldest first."""
    front = site.get(SITE).text
    archives = sorted({link[1] for link in _ARCHIVE.finditer(front)}, reverse=True)
    found: list[_Contest] = []
    for url in [SITE, *(urljoin(SITE, archive) for archive in archives)]:
        html = front if url == SITE else site.get(url).text
        listed = _season(html, url)
        found.extend(contest for contest in listed if contest.held > released_after)
        if any(contest.held <= released_after for contest in listed):
            break
    return sorted(found, key=lambda contest: (contest.held, contest.code))


def _season(html: str, url: str) -> list[_Contest]:
    """The contests the season page ``html`` at ``url`` lists."""
    season = _SEASON.search(html)
    if season is None:
        raise FormatError(f"{url} names no season")
    contests: list[_Contest] = []
    for cell in _CELL.finditer(html):
        contest = _CONTEST.search(cell[1])
        held = _DAY.search(cell[1])
        if contest is None or held is None:
            continue
        number = contest[1]
        contests.append(
            _Contest(
                season=f"{season[1]}_{season[2]}",
                code="coi" if number is None else f"contest{number}",
                title=f"COCI {season[1]}/{season[2]}, "
                + ("Croatian Olympiad in Informatics" if number is None else f"contest {number}"),
                held=date(int(held[3]), int(held[2]), int(held[1])),
                links={link[2]: urljoin(url, link[1]) for link in _LINK.finditer(cell[1])},
            )
        )
    return contests


def _collect_contest(site: Site, contest: _Contest, directory: Path) -> Iterator[Collected]:
    if "Tasks" not in contest.links or "Test data" not in contest.links:
        yield Exclusion(id=contest.id, reason="publishes no tasks or no test data yet")
        return
    try:
        tasks = _fetch(site, contest, directory)
    except (SourceError, FormatError) as error:
        yield Exclusion(id=contest.id, reason=f"contest not fetched: {error}")
        return
    for position, task in enumerate(tasks):
        problem_id = f"{contest.id}-{_folded(task.name)}"
        read = functools.partial(_candidate, contest, position, task, directory, problem_id)
        yield excluding(problem_id, read)


def _fetch(site: Site, contest: _Contest, directory: Path) -> list[Task]:
    """Downloads the contest's files into ``directory`` and reads its tasks."""
    directory.mkdir(parents=True)
    files = {"Tasks": "tasks.pdf", "Test data": "tests.zip", "Solutions": "solutions.zip"}
    for kind, name in files.items():
        if kind in contest.links:
            site.download(contest.links[kind], directory / name)
    extract(directory / "tests.zip", directory / "tests")
    if "Solutions" in contest.links:
        extract(directory / "solutions.zip", directory / "solutions")
    return read_tasks(read(directory / "tasks.pdf"))


def read_tasks(items: Sequence[Item]) -> list[Task]:
    """The tasks of a tasks PDF whose lines and images are ``items``, in order. A page without
    a task's header, such as the cover, is skipped."""
    tasks: dict[str, Task] = {}
    for page in sorted({item.page for item in items}):
        on_page = [item for item in items if item.page == page]
        header = next(
            (item for item in on_page if isinstance(item, Line) and _LIMITS.search(item.plain)),
            None,
        )
        if header is None:
            continue
        limits = _LIMITS.search(header.plain)
        named = (
            _TASK.search(item.plain)
            for item in on_page
            if isinstance(item, Line) and item.top >= header.top
        )
        name = next((found[1].strip() for found in named if found is not None), None)
        if limits is None or name is None:
            raise FormatError(f"page {page} of the tasks has a header without a task's name")
        body = [item for item in on_page if item.top < header.top and not _is_dropped(item, name)]
        task = tasks.setdefault(
            name,
            Task(
                name=name,
                time_seconds=float(limits[1]),
                memory_bytes=int(limits[2]) * 2**20,
                items=[],
            ),
        )
        task.items.extend(body)
    return list(tasks.values())


def _is_dropped(item: Item, name: str) -> bool:
    """Whether ``item`` is a page's footer or the task's title."""
    return isinstance(item, Line) and (
        _FOOTER.match(item.plain) is not None or item.plain == f"Task {name}"
    )


def statement(task: Task) -> str:
    """The task's statement as Markdown, without its examples and with their clarifications as
    notes."""
    examples = next(
        (
            index
            for index, item in enumerate(task.items)
            if isinstance(item, Line) and item.plain == "Examples" and item.fragments[0].bold
        ),
        len(task.items),
    )
    notes = list(
        dropwhile(
            lambda item: not (isinstance(item, Line) and item.plain.startswith("Clarification")),
            task.items[examples:],
        )
    )
    text = markdown(task.items[:examples])
    return f"{text}\n# Note\n\n{markdown(notes)}" if notes else text


def _candidate(
    contest: _Contest, position: int, task: Task, directory: Path, problem_id: str
) -> Collected:
    folded = _folded(task.name)
    tests = published_tests(directory / "tests" / folded, _named)
    samples = [test for test in tests if test.name.startswith("sample/")]
    text = statement(task)
    if is_interactive(text):
        raise RefusedError("interactive problem")
    if accepts_any_answer(text):
        raise RefusedError(ANY_ANSWER)
    output = _OUTPUT.search(text)
    solution = directory / "solutions" / f"{folded}.py"
    page = Page(
        statement=render(parse(text, "commonmark_x"), title=task.name, samples=samples),
        samples=samples,
        time_seconds=task.time_seconds,
        memory_bytes=task.memory_bytes,
        judge=stated_judge("" if output is None else output[1]),
        references=(python(read_text(solution)),) if solution.is_file() else (),
        tests=tuple(test for test in tests if test not in samples),
    )
    return page.candidate(
        problem_id=problem_id,
        source=SOURCE,
        contest=f"{contest.season}-{contest.code}",
        name=task.name,
        started=contest.held,
        difficulty=DIFFICULTIES[position] if position < len(DIFFICULTIES) else "hard",
        licence=LICENSE,
        credit=f"{contest.title}, task {task.name}: {contest.links['Tasks']}",
    )


def _named(file: str) -> tuple[str, str] | None:
    """A sample's or a test's name and its answer file's, when ``file`` is its input."""
    found = _TEST.match(file)
    if found is None:
        return None
    kind = "sample" if found[1] else "secret"
    return f"{kind}/{found[2]}", file.replace(".in.", ".out.", 1)


def _folded(name: str) -> str:
    """The task's name as its test data and solution are named: lower case ASCII letters and
    digits, such as ``cokolada`` for Čokolada."""
    decomposed = unicodedata.normalize("NFKD", name.replace("Đ", "D").replace("đ", "d"))
    return re.sub(r"[^a-z0-9]", "", decomposed.lower())
