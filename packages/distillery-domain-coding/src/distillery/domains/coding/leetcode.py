"""LeetCode problems, read from doocs/leetcode at a fixed commit; their tests are generated
(ADR-0042, ADR-0057).

doocs/leetcode keeps every LeetCode contest with its start and its four problems in order
(``solution/contest.json``), every problem's statement and starter code (``solution/
result.json``), and a README per problem with its solutions in several languages. Each problem
of a contest that started after the release is read from those files, checked out sparsely
(``distillery.domains.coding.git``).

A solution is a class that LeetCode calls, so a problem's ``Call`` is read from its C++ starter
code. Its samples are its statement's examples, written as the harness reads and writes them
(``distillery.domains.coding.harness``). LeetCode states no time limit, so the Python limit is
derived from the doocs Python solutions, which, with the C++ ones, also vote when the tests are
generated. A problem's difficulty is its position in its contest. Paid problems, and those whose
calls take or return a type the harness does not support or that return nothing, are excluded.
"""

import html
import json
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final, Literal
from urllib.parse import unquote

from pydantic import BaseModel, Field, JsonValue, TypeAdapter, ValidationError

from distillery.core.api import FrozenModel
from distillery.domains.coding.contest_sites import Page, RefusedError, excluding, sample_tests
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.generation import ALIASES, code_blocks
from distillery.domains.coding.git import Repository, Revision, check_out_files, checkout
from distillery.domains.coding.harness import parameter_type, written
from distillery.domains.coding.records import (
    Call,
    Collected,
    DefaultJudge,
    Language,
    Method,
    Parameter,
    Program,
    Test,
)
from distillery.domains.coding.statement import parse, render
from distillery.domains.coding.web import Fetching

SOURCE: Final = "leetcode"
SOLUTIONS_SITE: Final = "https://github.com/doocs/leetcode"
REPOSITORY: Final = f"{SOLUTIONS_SITE}.git"

DIFFICULTIES: Final = ("easy", "medium", "medium-hard", "hard")
"""The difficulty of each problem of a contest, by its position."""

MEMORY_BYTES: Final = 2**30
"""The memory limit, which LeetCode does not state."""

TIME_MULTIPLIER: Final = 3.0
"""How many times the slowest doocs Python solution's time the Python limit is."""

TOLERANCE: Final = 1e-5
"""How far a float may be from the answer, as LeetCode's statements give it."""

LICENSE: Final = "LeetCode statement, for evaluation only; doocs/leetcode solutions, CC BY-SA 4.0"

_CONTESTS: Final = "solution/contest.json"
_PROBLEMS: Final = "solution/result.json"

_HIDDEN: Final = re.compile(r'<span style="opacity: 0[^"]*">.*?</span>', re.DOTALL)
"""A span the reader does not see, which some statements hide an instruction to models in."""
_EXAMPLE: Final = re.compile(r"<strong>(Input|Output):?\s*</strong>:?(.*?)</p>", re.DOTALL)
"""An example's input or output: what follows its label, to the end of the paragraph."""
_TAG: Final = re.compile(r"<[^>]+>")
_BREAK: Final = re.compile(r"<br\s*/?>")
_COMMENT: Final = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)
_CLASS: Final = re.compile(r"\bclass\s+(\w+)\s*\{")
_FUNCTION: Final = re.compile(
    r"^[ \t]*(?:(?P<returns>[\w:<>, *&]+?)[ \t]+)?(?P<name>\w+)\s*\((?P<parameters>[^)]*)\)\s*\{",
    re.MULTILINE,
)
_SOLUTIONS: Final = "## Solutions"


class LeetCodeSource(FrozenModel):
    """Every LeetCode contest, as doocs/leetcode keeps it at ``revision``."""

    kind: Literal["leetcode"] = "leetcode"
    revision: Revision
    repository: Repository = REPOSITORY

    @property
    def name(self) -> str:
        """The source's name, unique among a stage's sources."""
        return SOURCE

    def collect(self, fetching: Fetching) -> Iterator[Collected]:
        """Each problem of a contest that started after the release, read in the fetching's
        directory. Raises ``SourceError`` or ``FormatError`` when the repository cannot be
        read."""
        directory = fetching.directory
        checkout(directory, self.repository, self.revision, [f"/{_CONTESTS}", f"/{_PROBLEMS}"])
        contests = _read(directory / _CONTESTS, list[_Contest])
        problems = {p.slug: p for p in _read(directory / _PROBLEMS, list[_Problem])}
        later = sorted(
            (contest for contest in contests if contest.started > fetching.released_after),
            key=lambda contest: contest.start_time,
        )
        check_out_files(
            directory,
            [problems[s].readme for c in later for s in c.question_slugs if s in problems],
        )
        checked_out = _CheckedOut(directory, self.revision, problems)
        for contest in later:
            for position, slug in enumerate(contest.question_slugs):
                yield checked_out.read(contest, position, slug)


class _Contest(BaseModel):
    title: str = Field(alias="contest_title_en")
    slug: str = Field(alias="contest_title_slug")
    start_time: int = Field(alias="contest_start_time")
    question_slugs: list[str]

    @property
    def started(self) -> date:
        return datetime.fromtimestamp(self.start_time, UTC).date()


class _Snippet(BaseModel):
    language: str = Field(alias="langSlug")
    code: str


class _Problem(BaseModel):
    slug: str = Field(alias="question_title_slug")
    title: str = Field(alias="title_en")
    content: str | None = Field(default=None, alias="content_en")
    paid_only: bool = False
    url: str = Field(alias="url_en")
    path: str = Field(alias="relative_path_en")
    snippets: list[_Snippet] = Field(default=[], alias="code_snippets")

    @property
    def readme(self) -> str:
        """The path of the problem's README in English, from the repository's root."""
        return unquote(self.path).lstrip("/")

    def snippet(self, language: str) -> str:
        found = [snippet.code for snippet in self.snippets if snippet.language == language]
        if not found:
            raise FormatError(f"no {language} starter code")
        return found[0]


def _read[T](path: Path, kind: type[T]) -> T:
    try:
        return TypeAdapter(kind).validate_json(path.read_bytes())
    except (OSError, ValidationError) as error:
        raise FormatError(f"cannot read {path.name}: {error}") from None


@dataclass(frozen=True)
class _CheckedOut:
    """The repository checked out in ``directory`` at ``revision``, and its problems by slug."""

    directory: Path
    revision: str
    problems: Mapping[str, _Problem]

    def read(self, contest: _Contest, position: int, slug: str) -> Collected:
        """The problem ``slug``, the one at ``position`` in ``contest``, or why it is
        excluded."""
        problem_id = f"{SOURCE}-{contest.slug}-q{position + 1}"
        return excluding(problem_id, lambda: self._candidate(contest, position, slug, problem_id))

    def _candidate(self, contest: _Contest, position: int, slug: str, problem_id: str) -> Collected:
        if slug not in self.problems:
            raise FormatError(f"{_PROBLEMS} has no problem {slug}")
        problem = self.problems[slug]
        page = _page(problem, self.directory / problem.readme)
        path = problem.path.lstrip("/")
        return page.candidate(
            problem_id=problem_id,
            source=SOURCE,
            contest=contest.slug,
            name=problem.title,
            started=contest.started,
            difficulty=DIFFICULTIES[min(position, len(DIFFICULTIES) - 1)],
            licence=LICENSE,
            credit=f"{contest.title}, problem Q{position + 1}: {problem.url}; solutions: "
            f"{SOLUTIONS_SITE}/blob/{self.revision}/{path}",
        )


def _page(problem: _Problem, readme: Path) -> Page:
    if problem.paid_only:
        raise RefusedError("paid problem")
    if not problem.content:
        raise FormatError("no statement")
    call = read_call(problem.snippet("cpp"), problem.snippet("python3"))
    text = _HIDDEN.sub("", problem.content)
    returns = [method.returns for method in call.methods]
    tolerance = TOLERANCE if any("double" in kind for kind in returns) else None
    return Page(
        statement=render(parse(text, "html"), title=problem.title, samples=()),
        samples=read_examples(text, call),
        time_seconds=None,
        memory_bytes=MEMORY_BYTES,
        judge=DefaultJudge(
            case_sensitive=True,
            float_absolute_tolerance=tolerance,
            float_relative_tolerance=tolerance,
        ),
        time_multiplier=TIME_MULTIPLIER,
        call=call,
        references=references(readme),
    )


def read_call(cpp: str, python: str) -> Call:
    """How a solution is called, read from its C++ starter code ``cpp``, with ``python`` the
    Python one. Raises ``FormatError`` for a type the harness does not support, and
    ``RefusedError`` for a ``Solution`` whose method returns nothing, since it changes its
    arguments in place."""
    code = re.sub(r"\s*([*&])\s*", r"\1 ", _COMMENT.sub("", cpp))
    named = _CLASS.search(code)
    if named is None:
        raise FormatError("the C++ starter code has no class")
    class_name = named[1]
    constructor: tuple[Parameter, ...] | None = None
    methods: list[Method] = []
    for function in _FUNCTION.finditer(code, named.end()):
        if function["returns"] is not None:
            methods.append(
                Method(
                    name=function["name"],
                    parameters=_parameters(function["parameters"]),
                    returns=_type(function["returns"], returning=True),
                )
            )
        elif function["name"] == class_name:
            constructor = _parameters(function["parameters"])
    if class_name == "Solution":
        if len(methods) != 1:
            raise FormatError(f"Solution has {len(methods)} methods, not one")
        if methods[0].returns == "void":
            raise RefusedError("the solution returns nothing and changes its arguments in place")
    elif constructor is None:
        raise FormatError(f"{class_name} has no constructor")
    return Call(
        class_name=class_name,
        constructor=constructor,
        methods=tuple(methods),
        starters={Language.CPP: cpp, Language.PYTHON: python},
    )


def read_examples(text: str, call: Call) -> list[Test]:
    """The examples of the statement ``text``, as tests. Raises ``FormatError`` when one does
    not fit ``call``."""
    found: dict[str, list[str]] = {"Input": [], "Output": []}
    for example in _EXAMPLE.finditer(text):
        found[example[1]].append(html.unescape(_TAG.sub("", _BREAK.sub("\n", example[2]))))
    given = [_arguments(example, call) for example in found["Input"]]
    answers: list[str] = []
    for (names, _), output in zip(given, found["Output"], strict=False):
        answers.append(written(call, _json(output), names))
    return sample_tests([lines for _, lines in given], answers)


def references(readme: Path) -> tuple[Program, ...]:
    """The Python and C++ solutions in the ``readme`` of a problem, in its order, without the
    empty ones it keeps for solutions not written yet, or none when it cannot be read."""
    try:
        text = readme.read_text()
    except OSError:
        return ()
    _, _, solutions = text.partition(_SOLUTIONS)
    return tuple(
        Program(language=language, source=code)
        for info, code in code_blocks(solutions)
        for language in Language
        if info in ALIASES[language] and code.strip()
    )


def _arguments(example: str, call: Call) -> tuple[list[str], str]:
    """The names of the calls the input ``example`` makes, for a design problem, and the
    input as the harness reads it."""
    if call.constructor is not None:
        lines = [line for line in example.splitlines() if line.strip()]
        if len(lines) != 2:
            raise FormatError(f"example input {example!r} is not two lines")
        names, calls = _json(lines[0]), _json(lines[1])
        if not isinstance(names, list) or not all(isinstance(n, str) for n in names):
            raise FormatError(f"example calls {lines[0]!r} are not names")
        return [str(n) for n in names], f"{json.dumps(names)}\n{json.dumps(calls)}"
    parameters = call.methods[0].parameters
    pattern = r",\s*".join(rf"{re.escape(p.name)}\s*=\s*(.*?)" for p in parameters)
    matched = re.fullmatch(rf"\s*{pattern}\s*", example, re.DOTALL)
    if matched is None:
        names = ", ".join(p.name for p in parameters)
        raise FormatError(f"example input {example.strip()!r} does not give {names}")
    return [], "\n".join(json.dumps(_json(value)) for value in matched.groups())


def _json(text: str) -> JsonValue:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        raise FormatError(f"{text.strip()!r} is not JSON") from None


def _parameters(text: str) -> tuple[Parameter, ...]:
    found: list[Parameter] = []
    for declared in _split(text):
        kind, _, name = declared.rpartition(" ")
        found.append(Parameter(name=name.strip("*& "), type=_type(kind, returning=False)))
    return tuple(found)


def _split(text: str) -> Sequence[str]:
    """The parameters declared in ``text``, split at its commas outside angle brackets."""
    found: list[str] = []
    depth, start = 0, 0
    for index, character in enumerate(text + ","):
        depth += {"<": 1, ">": -1}.get(character, 0)
        if character == "," and depth == 0:
            if text[start:index].strip():
                found.append(" ".join(text[start:index].split()))
            start = index + 1
    return found


def _type(cpp: str, *, returning: bool) -> str:
    kind = " ".join(cpp.replace("const ", "").replace("&", "").split())
    kind = re.sub(r"\s*([<>*])\s*", r"\1", kind)
    if returning and kind == "void":
        return "void"
    return parameter_type(kind)
