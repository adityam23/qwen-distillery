"""Codeforces problems, whose tests are generated (ADR-0042, ADR-0052).

The API lists the finished contests, and the problem set with each problem's rating and tags.
The problem set lists a problem that parallel divisions share once. Each problem of a contest
that started after the release is read from its page in the problem set, the problem pages
Codeforces's ``robots.txt`` lets crawlers fetch: the statement, the time and memory limits, the
samples and the float tolerance the output section states, if any. Requests are
``REQUEST_SECONDS`` apart, as the API asks.

Interactive and special (``*special``) problems are excluded, as are those without a rating
yet and those whose page cannot be read. Text a page hides (``text-hidden``), such as
instructions meant for language models, is dropped. Codeforces does not let crawled pages train
models, so each problem's licence says it is for evaluation only.
"""

import math
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Final, Literal

import httpx
from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter, ValidationError
from pydantic.alias_generators import to_camel

from distillery.core.api import FrozenModel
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
from distillery.domains.coding.records import (
    Candidate,
    Collected,
    DefaultJudge,
    Exclusion,
    Test,
    TestKind,
)
from distillery.domains.coding.statement import Statement, parse, render
from distillery.domains.coding.web import Robots, SourceError

SOURCE: Final = "codeforces"
SITE: Final = "https://codeforces.com"
REQUEST_SECONDS: Final = 2.0
"""The pause before each request after the first."""

LICENSE: Final = (
    "Codeforces statement, for evaluation only: codeforces.com does not allow training on it "
    "(robots.txt Content-Signal ai-train=no)"
)

DIFFICULTIES: Final = ((1200, "easy"), (1800, "medium"), (2400, "medium-hard"))
"""The difficulty of a problem rated at most each rating; a higher rating is ``hard``."""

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
_ERROR: Final = re.compile(r"(absolute|relative)(?:\s+or\s+(absolute|relative))?\s+error")
_POWER: Final = re.compile(r"10\s*\^\s*\{?\s*-\s*(\d+)\s*\}?")
_SECONDS: Final = re.compile(r"(\d+(?:\.\d+)?) seconds?")
_MEGABYTES: Final = re.compile(r"(\d+) megabytes")


class CodeforcesSource(FrozenModel):
    """Every Codeforces contest, gym contests aside."""

    kind: Literal["codeforces"] = "codeforces"

    @property
    def name(self) -> str:
        """The source's name, unique among a stage's sources."""
        return SOURCE


def difficulty(rating: int) -> str:
    """The difficulty of a problem with ``rating``."""
    return next((name for highest, name in DIFFICULTIES if rating <= highest), "hard")


def collect(
    client: httpx.Client, released_after: date, sleep: Callable[[float], None]
) -> Iterator[Collected]:
    """Each problem of the contests that started after ``released_after``. Raises
    ``SourceError`` or ``FormatError`` when the API cannot be read."""
    site = _Site(client, sleep)
    contests = {
        contest.id: contest
        for contest in site.api("contest.list", list[_Contest], gym="false")
        if contest.phase == "FINISHED"
        and contest.start_time_seconds is not None
        and contest.started > released_after
    }
    listed = site.api("problemset.problems", _ProblemSet)
    for problem in listed.problems:
        if problem.contest_id in contests:
            yield _read(site, problem, contests[problem.contest_id])


@dataclass(frozen=True)
class Page:
    """What a problem's page says about it."""

    statement: Statement
    samples: list[Test]
    time_seconds: float
    memory_bytes: int
    judge: DefaultJudge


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
        judge=_judge(output),
    )


class _ApiModel(BaseModel):
    model_config = ConfigDict(frozen=True, alias_generator=to_camel)


class _Contest(_ApiModel):
    id: int
    name: str
    phase: str
    start_time_seconds: int | None = None

    @property
    def started(self) -> date:
        assert self.start_time_seconds is not None
        return datetime.fromtimestamp(self.start_time_seconds, UTC).date()


class _Problem(_ApiModel):
    contest_id: int
    index: str
    name: str
    type: str
    rating: int | None = None
    tags: tuple[str, ...] = ()


class _Reply(_ApiModel):
    status: str
    comment: str | None = None
    result: JsonValue = None


class _ProblemSet(_ApiModel):
    problems: tuple[_Problem, ...]


class _Site:
    """Codeforces, fetched ``REQUEST_SECONDS`` apart where its ``robots.txt`` allows."""

    def __init__(self, client: httpx.Client, sleep: Callable[[float], None]) -> None:
        self._client = client
        self._sleep = sleep
        self._robots = Robots(SITE, client)

    def get(self, url: str, **params: str) -> httpx.Response:
        self._robots.check(url)
        self._sleep(REQUEST_SECONDS)
        try:
            response = self._client.get(url, params=params)
            response.raise_for_status()
        except httpx.HTTPError as error:
            raise SourceError(f"cannot fetch {url}: {error}") from None
        return response

    def api[T](self, method: str, result: type[T], **params: str) -> T:
        content = self.get(f"{SITE}/api/{method}", **params).content
        try:
            reply = _Reply.model_validate_json(content)
        except ValidationError as error:
            raise FormatError(f"{method} replied what is not an API reply: {error}") from None
        if reply.status != "OK":
            raise SourceError(f"{method} failed: {reply.comment}")
        try:
            return TypeAdapter(result).validate_python(reply.result)
        except ValidationError as error:
            raise FormatError(f"{method} does not hold what it should: {error}") from None


def _read(site: _Site, problem: _Problem, contest: _Contest) -> Collected:
    problem_id = f"{SOURCE}-{problem.contest_id}-{problem.index}".lower()
    reason = _refusal(problem)
    if reason is not None:
        return Exclusion(id=problem_id, reason=reason)
    assert problem.rating is not None
    url = f"{SITE}/problemset/problem/{problem.contest_id}/{problem.index}"
    try:
        page = read_page(site.get(url).text, problem.name)
    except (SourceError, FormatError) as error:
        return Exclusion(id=problem_id, reason=str(error))
    candidate = Candidate(
        id=problem_id,
        source=SOURCE,
        contest=str(contest.id),
        name=problem.name,
        date=contest.started,
        difficulty=difficulty(problem.rating),
        statement=page.statement.markdown,
        figure=page.statement.figure,
        tests=TestKind.GENERATED,
        judge=page.judge,
        memory_bytes=page.memory_bytes,
        license=LICENSE,
        credits=f"{contest.name}, problem {problem.index}: {url}",
        source_time_seconds=page.time_seconds,
        time_multiplier=1.0,
        references=(),
    )
    return candidate, page.samples


def _refusal(problem: _Problem) -> str | None:
    if problem.type != "PROGRAMMING":
        return f"{problem.type.lower()} problem, not a programming one"
    for tag, reason in _EXCLUDED_TAGS.items():
        if tag in problem.tags:
            return reason
    return None if problem.rating is not None else "no rating yet, so no difficulty"


def _judge(output: str) -> DefaultJudge:
    """The default judge, with the float tolerance the output section ``output`` states."""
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


def _samples(block: JsonValue) -> list[Test]:
    given, answers = (
        [_content(code) for code in matching(matching(block, _div(part)), _code)]
        for part in ("input", "output")
    )
    if not given or len(given) != len(answers):
        raise FormatError(f"{len(given)} sample inputs and {len(answers)} outputs")
    return [
        Test(name=f"sample/{number}", input=text, answer=answer)
        for number, (text, answer) in enumerate(zip(given, answers, strict=True), start=1)
    ]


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
    """A sample's text, ending in one newline. A page whose sample lines are divs keeps the text
    whole in the ``data-content`` attribute; others hold it as the block's own text."""
    pairs = dict(_pair(pair) for pair in elements(attributes(code)[2]))
    content = pairs.get("data-content", str(parts(code)[1]))
    return content.rstrip("\n") + "\n"


def _inlines(blocks: list[JsonValue]) -> list[JsonValue]:
    """The inlines of the first of ``blocks`` when it is a ``Plain`` or ``Para``."""
    first = blocks[0] if blocks else None
    return parts(first) if is_element(first, "Plain") or is_element(first, "Para") else []


def _pair(pair: JsonValue) -> tuple[str, str]:
    assert isinstance(pair, list)
    return str(pair[0]), str(pair[1])
