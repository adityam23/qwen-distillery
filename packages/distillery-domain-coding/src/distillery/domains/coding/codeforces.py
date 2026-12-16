"""Codeforces problems, whose tests are generated (ADR-0042, ADR-0052, ADR-0065).

The API lists the finished contests, and the problem set with each problem's rating and tags.
The problem set lists a problem that parallel divisions share once. Each problem of a contest
that started after the release is read from its page in the problem set, the problem pages
Codeforces's ``robots.txt`` lets crawlers fetch: the statement, the time and memory limits, the
samples and the float tolerance the output section states, if any. Requests are
``REQUEST_SECONDS`` apart, as the API asks (``distillery.domains.coding.web``).

Codeforces refuses some data centres' addresses. The API and the pages are read from
codeforces.com, then through the source's relay, if it names one, a reverse proxy to
codeforces.com on the tailnet. A route that replies ``403 Forbidden``, or does not reply at all, is
not asked again, so a dead route costs one timeout rather than one per problem. A page no route
answers is read from Luogu's copy (``distillery.domains.coding.luogu``), which the
credit then names too.

Interactive and special (``*special``) problems are excluded, as are those without a rating
yet and those whose page cannot be read. Text a page hides (``text-hidden``), such as
instructions meant for language models, is dropped. Codeforces does not let crawled pages train
models, so each problem's licence says it is for evaluation only.
"""

import re
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, date, datetime
from http import HTTPStatus
from typing import Final, Literal

import httpx
from pydantic import JsonValue

from distillery.core.api import FrozenModel
from distillery.domains.coding import luogu
from distillery.domains.coding.contest_sites import (
    Bands,
    Found,
    Page,
    RefusedError,
    Unread,
    difficulty,
    sample_tests,
    stated_judge,
)
from distillery.domains.coding.document import (
    attributes,
    children,
    classes,
    elements,
    is_element,
    matching,
    parts,
    splice,
    text,
)
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.records import Collected, Test
from distillery.domains.coding.statement import parse, render
from distillery.domains.coding.web import (
    CamelModel,
    Fetching,
    Site,
    SourceError,
    decoded,
    validated,
)

SOURCE: Final = "codeforces"
SITE: Final = "https://codeforces.com"

LICENSE: Final = (
    "Codeforces statement, for evaluation only: codeforces.com does not allow training on it "
    "(robots.txt Content-Signal ai-train=no)"
)

DIFFICULTIES: Final[Bands] = ((1200, "easy"), (1800, "medium"), (2400, "medium-hard"))
"""The difficulty bands of Codeforces's ratings."""

_EXCLUDED_TAGS: Final = {"interactive": "interactive problem", "*special": "special problem"}
_HIDDEN: Final = "text-hidden"
_STYLES: Final = {
    "tex-font-style-tt": "Code",
    "tex-font-style-bf": "Strong",
    "tex-font-style-it": "Emph",
    "tex-font-style-sl": "Emph",
    "tex-font-style-underline": "Underline",
}
"""The pandoc element each of the page's font classes becomes."""
_SECONDS: Final = re.compile(r"(\d+(?:\.\d+)?) seconds?")
_MEGABYTES: Final = re.compile(r"(\d+) megabytes")


class CodeforcesSource(FrozenModel):
    """Every Codeforces contest, gym contests aside."""

    kind: Literal["codeforces"] = "codeforces"
    relay: str | None = None
    """The URL of a reverse proxy to codeforces.com to read through when codeforces.com does not
    answer, such as one on the tailnet that runs where Codeforces answers."""

    @property
    def name(self) -> str:
        """The source's name, unique among a stage's sources."""
        return SOURCE

    def collect(self, fetching: Fetching) -> Iterator[Found]:
        """Each problem of the contests that started after the release. Raises
        ``SourceError`` or ``FormatError`` when the API cannot be read."""
        routes = [SITE] if self.relay is None else [SITE, self.relay.rstrip("/")]
        return _collect(_Routes(fetching, routes), fetching.released_after)


class _Routes:
    """The routes to Codeforces, in order, and Luogu; each site's ``robots.txt`` is read the
    first time it is asked. A route that replied ``403 Forbidden``, or did not reply, is not asked
    again."""

    def __init__(self, fetching: Fetching, codeforces: list[str]) -> None:
        self._fetching = fetching
        self._codeforces = codeforces
        self._sites: dict[str, Site] = {}

    def codeforces(self, path: str, params: Mapping[str, str] | None = None) -> httpx.Response:
        """The reply of the first route to Codeforces that answers ``path``. Raises
        ``SourceError`` with each route's failure when none does."""
        failures: list[str] = []
        for route in list(self._codeforces):
            try:
                return self._site(route).get(f"{route}{path}", params)
            except SourceError as error:
                if error.status in (HTTPStatus.FORBIDDEN, None):
                    self._codeforces.remove(route)
                failures.append(str(error))
        raise SourceError("; ".join(failures) or "every route to Codeforces refuses")

    def luogu(self, url: str) -> httpx.Response:
        """The reply of Luogu to ``url``. Raises ``SourceError`` when it fails."""
        return self._site(luogu.SITE).get(url)

    def _site(self, route: str) -> Site:
        if route not in self._sites:
            self._sites[route] = self._fetching.site(route)
        return self._sites[route]


def _collect(routes: _Routes, released_after: date) -> Iterator[Found]:
    contests = {
        contest.id: contest
        for contest in _call(routes, "contest.list", list[_Contest], gym="false")
        if contest.phase == "FINISHED"
        and contest.start_time_seconds is not None
        and contest.started > released_after
    }
    listed = _call(routes, "problemset.problems", _ProblemSet)
    for problem in listed.problems:
        if problem.contest_id in contests:
            yield _read(routes, problem, contests[problem.contest_id])


def read_page(html: str, title: str) -> Page:
    """The problem ``title`` as its page ``html`` states it. Raises ``FormatError``."""
    html = re.sub(r"\$\$\$\$\$\$(.+?)\$\$\$\$\$\$", r"$$\1$$", html, flags=re.DOTALL)
    html = re.sub(
        r"\$\$\$(.+?)\$\$\$", lambda match: f"${match[1].strip()}$", html, flags=re.DOTALL
    )
    document = parse(html, "html+tex_math_dollars")
    found = matching(splice(document["blocks"], _clean), _div("problem-statement"))
    if not found:
        raise FormatError("no problem statement on the page")
    header: Mapping[str, str] = {}
    samples: list[Test] = []
    body: list[JsonValue] = []
    output = ""
    for block in children(found[0]):
        names = classes(block)
        if "header" in names:
            header = _properties(block)
        elif "sample-tests" in names:
            samples = _samples(block)
        else:
            body.extend(_section(block))
            if "output-specification" in names:
                output = text(block)
    if header.get("input-file") != "standard input" or (
        header.get("output-file") != "standard output"
    ):
        raise FormatError("reads or writes files, not standard input and output")
    statement = render({**document, "blocks": body}, title=title, samples=samples)
    return Page(
        statement=statement,
        samples=samples,
        time_seconds=float(_match(_SECONDS, header.get("time-limit", ""), "time limit")),
        memory_bytes=int(_match(_MEGABYTES, header.get("memory-limit", ""), "memory limit"))
        * 2**20,
        judge=stated_judge(output),
    )


class _Contest(CamelModel):
    id: int
    name: str
    phase: str
    start_time_seconds: int | None = None

    @property
    def started(self) -> date:
        assert self.start_time_seconds is not None
        return datetime.fromtimestamp(self.start_time_seconds, UTC).date()


class _Problem(CamelModel):
    contest_id: int
    index: str
    name: str
    type: str
    rating: int | None = None
    tags: tuple[str, ...] = ()


class _Reply(CamelModel):
    status: str
    comment: str | None = None
    result: JsonValue = None


class _ProblemSet(CamelModel):
    problems: tuple[_Problem, ...]


def _call[T](routes: _Routes, method: str, result: type[T], **params: str) -> T:
    """The ``result`` of the Codeforces API ``method``. Raises ``SourceError`` when it fails."""
    reply = decoded(routes.codeforces(f"/api/{method}", params), _Reply)
    if reply.status != "OK":
        raise SourceError(f"{method} failed: {reply.comment}")
    return validated(reply.result, result, method)


def _read(routes: _Routes, problem: _Problem, contest: _Contest) -> Unread:
    problem_id = f"{SOURCE}-{problem.contest_id}-{problem.index}".lower()
    return Unread(problem_id, lambda: _candidate(routes, problem, contest, problem_id))


def _candidate(routes: _Routes, problem: _Problem, contest: _Contest, problem_id: str) -> Collected:
    rating = _rating(problem)
    path = f"/problemset/problem/{problem.contest_id}/{problem.index}"
    credit = f"{contest.name}, problem {problem.index}: {SITE}{path}"
    try:
        page = read_page(routes.codeforces(path).text, problem.name)
    except SourceError as error:
        copy = luogu.page_url(problem.contest_id, problem.index)
        try:
            page = luogu.read_page(routes.luogu(copy).text, problem.name)
        except SourceError as fallback:
            raise SourceError(f"{error}; {fallback}") from None
        credit = f"{credit}, read from Luogu's copy: {copy}"
    return page.candidate(
        problem_id=problem_id,
        source=SOURCE,
        contest=str(contest.id),
        name=problem.name,
        started=contest.started,
        difficulty=difficulty(rating, DIFFICULTIES),
        licence=LICENSE,
        credit=credit,
    )


def _rating(problem: _Problem) -> int:
    """The problem's rating. Raises ``RefusedError`` when the set does not take it."""
    if problem.type != "PROGRAMMING":
        raise RefusedError(f"{problem.type.lower()} problem, not a programming one")
    for tag, reason in _EXCLUDED_TAGS.items():
        if tag in problem.tags:
            raise RefusedError(reason)
    if problem.rating is None:
        raise RefusedError("no rating yet, so no difficulty")
    return problem.rating


def _samples(block: JsonValue) -> list[Test]:
    given, answers = (
        [_content(code) for code in matching(matching(block, _div(part)), _code)]
        for part in ("input", "output")
    )
    return sample_tests(given, answers)


def _section(block: JsonValue) -> list[JsonValue]:
    """The blocks of a part of the statement; a Div that starts with a section title, such as
    ``Input``, starts with a level 1 heading instead."""
    if not is_element(block, "Div"):
        return [block]
    blocks = children(block)
    if blocks and "section-title" in classes(blocks[0]):
        heading = _inlines(children(blocks[0]))
        return [{"t": "Header", "c": [1, ["", [], []], heading]}, *blocks[1:]]
    return blocks


def _properties(header: JsonValue) -> dict[str, str]:
    """The header's properties by class, such as ``time-limit``, without their titles."""
    properties: dict[str, str] = {}
    for block in children(header):
        names = classes(block)
        if names:
            shown = [part for part in children(block) if "property-title" not in classes(part)]
            properties[names[0]] = " ".join(text(part) for part in shown).strip()
    return properties


def _match(pattern: re.Pattern[str], value: str, what: str) -> str:
    found = pattern.fullmatch(value)
    if found is None:
        raise FormatError(f"{what} {value!r} is not understood")
    return found[1]


def _clean(node: JsonValue) -> list[JsonValue] | None:
    """Drops what the page hides, and replaces a span by the style its class names, or by its
    contents."""
    names = classes(node)
    if _HIDDEN in names:
        return []
    if not is_element(node, "Span"):
        return None
    contents = children(node)
    style = next((_STYLES[name] for name in names if name in _STYLES), None)
    if style == "Code":
        return [{"t": "Code", "c": [["", [], []], text(splice(contents, _clean))]}]
    if style is not None:
        return [{"t": style, "c": contents}]
    return contents


def _code(node: JsonValue) -> bool:
    return is_element(node, "CodeBlock")


def _div(name: str) -> Callable[[JsonValue], bool]:
    """Whether a node is a Div with the class ``name``."""
    return lambda node: is_element(node, "Div") and name in classes(node)


def _content(code: JsonValue) -> str:
    """A sample's text. A page whose sample lines are divs keeps the text
    whole in the ``data-content`` attribute; others hold it as the block's own text."""
    pairs = dict(_pair(pair) for pair in elements(attributes(code)[2]))
    return pairs.get("data-content", str(parts(code)[1]))


def _inlines(blocks: list[JsonValue]) -> list[JsonValue]:
    """The inlines of the first of ``blocks`` when it is a ``Plain`` or ``Para``."""
    first = blocks[0] if blocks else None
    return parts(first) if is_element(first, "Plain") or is_element(first, "Para") else []


def _pair(pair: JsonValue) -> tuple[str, str]:
    assert isinstance(pair, list)
    return str(pair[0]), str(pair[1])
