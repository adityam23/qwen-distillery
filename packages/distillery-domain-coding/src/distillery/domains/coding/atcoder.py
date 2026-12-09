"""AtCoder problems, whose tests are generated (ADR-0042, ADR-0056).

AtCoder Problems (kenkoooo.com) lists every contest, the problems each contest used, and an
estimated difficulty for most problems. A problem's date is the start of the first contest that
used it, so problems that later contests reuse, as AtCoder Daily Training does, keep the date
they were first published. Each problem first published after the release is read from its task
page in that first contest, in English: the statement, the time and memory limits, the score,
the samples and the float tolerance the output section states, if any. Requests are
``REQUEST_SECONDS`` apart (``distillery.domains.coding.web``).

Problems of heuristic contests, which are scored rather than judged, are excluded, as are
interactive problems, problems without an English statement and those whose page cannot be
read. A problem's difficulty is the band its estimated difficulty falls in, or, when it has
none yet, the band its score does. AtCoder's ``robots.txt`` shuts out crawlers that gather
training data, so each problem's licence says it is for evaluation only.
"""

import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Final, Literal

import httpx
from pydantic import BaseModel, JsonValue

from distillery.core.api import FrozenModel
from distillery.domains.coding.contest_sites import (
    Bands,
    Page,
    RefusedError,
    difficulty,
    excluding,
    is_interactive,
    sample_tests,
    stated_judge,
)
from distillery.domains.coding.document import children, is_element, parts, splice, text
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.records import Collected
from distillery.domains.coding.statement import parse, render
from distillery.domains.coding.web import Site

SOURCE: Final = "atcoder"
SITE: Final = "https://atcoder.jp"
LISTS: Final = "https://kenkoooo.com/atcoder/resources"
"""Where AtCoder Problems publishes its lists of contests and problems."""

LICENSE: Final = (
    "AtCoder statement, for evaluation only: atcoder.jp's robots.txt shuts out the crawlers "
    "that gather training data (Google-Extended, Applebot-Extended)"
)

RATING_DIFFICULTIES: Final[Bands] = ((400, "easy"), (1200, "medium"), (2000, "medium-hard"))
"""The difficulty bands of AtCoder Problems's estimated difficulty."""
SCORE_DIFFICULTIES: Final[Bands] = ((200, "easy"), (300, "medium"), (400, "medium-hard"))
"""The difficulty bands of a problem's score, for a problem without an estimated difficulty."""

_HEURISTIC: Final = re.compile(r"^ahc|heuristic", re.IGNORECASE)
"""What the id or the title of a heuristic contest matches."""
_ENGLISH: Final = '<span class="lang-en">'
_LIMITS: Final = re.compile(
    r"Time Limit:\s*(\d+(?:\.\d+)?)\s*sec\s*/\s*Memory Limit:\s*(\d+)\s*(?:MiB|MB)"
)
_SCORE: Final = re.compile(r"^Score\s*:\s*(\d+)\s*(?:pts|points?)\b")
_SAMPLE: Final = re.compile(r"^Sample (Input|Output) (\d+)$")
_VAR: Final = re.compile(r"<var>(.*?)</var>", re.DOTALL)
_PRE: Final = re.compile(r"<pre\b.*?</pre>", re.DOTALL)
_SPAN: Final = re.compile(r"<(/?)span\b")


class AtCoderSource(FrozenModel):
    """Every AtCoder contest."""

    kind: Literal["atcoder"] = "atcoder"

    @property
    def name(self) -> str:
        """The source's name, unique among a stage's sources."""
        return SOURCE

    def collect(
        self, client: httpx.Client, released_after: date, sleep: Callable[[float], None]
    ) -> Iterator[Collected]:
        """Each problem first published in a contest that started after ``released_after``.
        Raises ``SourceError`` or ``FormatError`` when the lists cannot be read."""
        lists = Site(LISTS, client, sleep)
        contests = {
            contest.id: contest for contest in lists.read(f"{LISTS}/contests.json", list[_Contest])
        }
        used = lists.read(f"{LISTS}/contest-problem.json", list[_Used])
        names = {
            problem.id: problem.name
            for problem in lists.read(f"{LISTS}/problems.json", list[_Problem])
        }
        estimates = lists.read(f"{LISTS}/problem-models.json", dict[str, _Estimate])
        site = Site(SITE, client, sleep)
        for contest, use in _first_uses(contests, used):
            if contest.started > released_after:
                yield _read(site, contest, use, names.get(use.problem_id), estimates)


class _Contest(BaseModel):
    id: str
    start_epoch_second: int
    title: str

    @property
    def started(self) -> date:
        return datetime.fromtimestamp(self.start_epoch_second, UTC).date()


class _Used(BaseModel):
    contest_id: str
    problem_id: str
    problem_index: str


class _Problem(BaseModel):
    id: str
    name: str


class _Estimate(BaseModel):
    difficulty: float | None = None


@dataclass(frozen=True)
class AtCoderPage(Page):
    """What a task page states about a problem, with its score if it states one."""

    score: int | None = None


def read_page(html: str, title: str) -> AtCoderPage:
    """The problem ``title`` as its task page ``html`` states it in English. Raises
    ``FormatError``, or ``RefusedError`` for an interactive problem."""
    limits = _LIMITS.search(html)
    if limits is None:
        raise FormatError("no time and memory limits on the page")
    english = _english(html)
    english = _PRE.sub(lambda pre: _VAR.sub(r"\1", pre[0]), english)
    english = _VAR.sub(lambda var: f"${var[1].strip()}$", english)
    document = parse(english, "html+tex_math_dollars")
    task = _Task()
    for block in _blocks(splice(document["blocks"], _unwrap)):
        task.add(block)
    if is_interactive(text(task.body)):
        raise RefusedError("interactive problem")
    tests = sample_tests(task.texts("Input"), task.texts("Output"))
    statement = render({**document, "blocks": task.statement()}, title=title, samples=tests)
    return AtCoderPage(
        statement=statement,
        samples=tests,
        time_seconds=float(limits[1]),
        memory_bytes=int(limits[2]) * 2**20,
        judge=stated_judge(text(task.output)),
        score=task.score,
    )


def _first_uses(
    contests: Mapping[str, _Contest], used: list[_Used]
) -> list[tuple[_Contest, _Used]]:
    """Each problem's first use, by the contest's start and then its id, in that order."""
    first: dict[str, tuple[_Contest, _Used]] = {}
    for use in used:
        contest = contests.get(use.contest_id)
        known = first.get(use.problem_id)
        if contest is not None and (known is None or _order(contest) < _order(known[0])):
            first[use.problem_id] = (contest, use)
    return sorted(first.values(), key=lambda pair: (_order(pair[0]), pair[1].problem_id))


def _order(contest: _Contest) -> tuple[int, str]:
    return contest.start_epoch_second, contest.id


def _read(
    site: Site,
    contest: _Contest,
    use: _Used,
    name: str | None,
    estimates: Mapping[str, _Estimate],
) -> Collected:
    problem_id = f"{SOURCE}-{contest.id}-{use.problem_index}".lower()
    estimate = estimates.get(use.problem_id, _Estimate()).difficulty
    return excluding(problem_id, lambda: _candidate(site, contest, use, name, estimate, problem_id))


def _candidate(
    site: Site,
    contest: _Contest,
    use: _Used,
    name: str | None,
    estimate: float | None,
    problem_id: str,
) -> Collected:
    if _HEURISTIC.search(contest.id) or _HEURISTIC.search(contest.title):
        raise RefusedError("heuristic contest, scored rather than judged")
    title = name or use.problem_index
    url = f"{SITE}/contests/{contest.id}/tasks/{use.problem_id}"
    page = read_page(site.get(url, {"lang": "en"}).text, title)
    if estimate is not None:
        level = difficulty(round(estimate), RATING_DIFFICULTIES)
    elif page.score is not None:
        level = difficulty(page.score, SCORE_DIFFICULTIES)
    else:
        raise RefusedError("no estimated difficulty and no score")
    return page.candidate(
        problem_id=problem_id,
        source=SOURCE,
        contest=contest.id,
        name=title,
        started=contest.started,
        difficulty=level,
        licence=LICENSE,
        credit=f"{contest.title}, problem {use.problem_index}: {url}",
    )


def _english(html: str) -> str:
    """The English statement in the page ``html``: the contents of its ``lang-en`` span. Raises
    ``FormatError`` when it has none."""
    start = html.find(_ENGLISH)
    if start < 0:
        raise FormatError("no English statement")
    start += len(_ENGLISH)
    depth = 1
    for tag in _SPAN.finditer(html, start):
        depth += -1 if tag[1] else 1
        if depth == 0:
            return html[start : tag.start()]
    raise FormatError("the English statement does not end")


def _unwrap(node: JsonValue) -> list[JsonValue] | None:
    """Replaces a Div, which each part and section of the page is, by its blocks."""
    return children(node) if is_element(node, "Div") else None


def _blocks(blocks: JsonValue) -> list[JsonValue]:
    assert isinstance(blocks, list)
    return blocks


class _Task:
    """The parts of an English statement, read block by block.

    The score's paragraph and the rules between parts are dropped. Each sample's input and
    output become tests, and whatever follows a sample's output, which explains it, becomes its
    note. Every other section stays, under a level 1 heading."""

    def __init__(self) -> None:
        self.body: list[JsonValue] = []
        self.output: list[JsonValue] = []
        self.score: int | None = None
        self._samples: dict[tuple[str, int], str] = {}
        self._notes: dict[int, list[JsonValue]] = {}
        self._sample: tuple[str, int] | None = None
        self._section: list[JsonValue] = self.body
        self._in_output = False

    def add(self, block: JsonValue) -> None:
        if is_element(block, "Header"):
            self._heading(block)
        elif is_element(block, "HorizontalRule"):
            return
        elif (
            self._sample is not None
            and self._sample not in self._samples
            and is_element(block, "CodeBlock")
        ):
            self._samples[self._sample] = str(parts(block)[1])
        elif self.score is None and (score := _SCORE.match(text(block).strip())) is not None:
            self.score = int(score[1])
        else:
            self._section.append(block)
            if self._in_output:
                self.output.append(block)

    def texts(self, kind: str) -> list[str]:
        """The samples' inputs or outputs, by ``kind``, in turn."""
        return [self._samples[key] for key in sorted(self._samples) if key[0] == kind]

    def statement(self) -> list[JsonValue]:
        """The statement's blocks, and then the samples' notes under a heading of their own."""
        notes: list[JsonValue] = [
            block
            for number, blocks in sorted(self._notes.items())
            if blocks
            for block in [_para(_strong(f"Sample {number}:")), *blocks]
        ]
        if not notes:
            return self.body
        return [*self.body, {"t": "Header", "c": [1, ["", [], []], [_str("Note")]]}, *notes]

    def _heading(self, header: JsonValue) -> None:
        _, attributes, title = parts(header)
        heading = text(title).strip()
        sample = _SAMPLE.match(heading)
        self._in_output = heading == "Output"
        if sample is None:
            self._sample = None
            self._section = self.body
            self.body.append({"t": "Header", "c": [1, attributes, title]})
            return
        self._sample = (sample[1], int(sample[2]))
        self._section = self._notes.setdefault(int(sample[2]), [])


def _para(inline: JsonValue) -> JsonValue:
    return {"t": "Para", "c": [inline]}


def _strong(value: str) -> JsonValue:
    return {"t": "Strong", "c": [_str(value)]}


def _str(value: str) -> JsonValue:
    return {"t": "Str", "c": value}
