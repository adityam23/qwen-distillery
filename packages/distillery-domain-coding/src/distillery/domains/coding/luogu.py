"""Luogu's copies of Codeforces problems, which ``codeforces`` reads when no route to Codeforces
answers (ADR-0065).

A problem's page holds the problem as JSON: its English statement in Markdown, with math between
``$`` and display math between ``$$$``, its samples, its time limit in milliseconds and its
memory limit in kilobytes. Luogu shows as plain text what Codeforces hides from readers, so a
statement that addresses language models or AI agents is refused rather than guessed at. Luogu
does not say whether a problem reads files.
"""

import json
import re
from typing import Final

from pydantic import Field

from distillery.domains.coding.contest_sites import Page, RefusedError, sample_tests, stated_judge
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.statement import parse, render
from distillery.domains.coding.web import CamelModel, validated

SITE: Final = "https://www.luogu.com.cn"

_CONTEXT: Final = re.compile(
    r'<script id="lentille-context" type="application/json">(.*?)</script>', re.DOTALL
)
_MATH: Final = re.compile(r"\$\$\$(?P<display>.+?)\$\$\$|\$(?P<inline>[^$\n]+?)\$", re.DOTALL)
_PADDING: Final = re.compile(r"(?<=\$) +(?=[.,;:!?)])|(?<=\() +(?=\$)")
"""The spaces Luogu puts between math and the punctuation around it."""
_ADDRESSES_MODELS: Final = re.compile(
    r"\b(?:LLMs?|(?:large )?language models?|AI (?:models?|agents?|assistants?))\b",
    re.IGNORECASE,
)
_ENGLISH: Final = "en"


def page_url(contest: int, index: str) -> str:
    """The URL of Luogu's copy of the Codeforces problem ``index`` of ``contest``."""
    return f"{SITE}/problem/CF{contest}{index}"


def read_page(html: str, title: str) -> Page:
    """The problem ``title`` as Luogu's page ``html`` copies it. Raises ``FormatError`` when the
    page holds no problem, and ``RefusedError`` when it has no English statement or its
    statement addresses language models."""
    found = _CONTEXT.search(html)
    if found is None:
        raise FormatError("no problem on Luogu's page")
    try:
        context = json.loads(found[1])
    except ValueError:
        raise FormatError("Luogu's page does not hold JSON") from None
    data = validated(context, _Context, "Luogu's page").data
    content = data.translations.get(_ENGLISH, data.problem.content)
    if content.locale != _ENGLISH:
        raise RefusedError("no English statement on Luogu")
    sections = [
        content.background,
        content.description,
        f"# Input\n\n{content.format_i}",
        f"# Output\n\n{content.format_o}",
        content.hint and f"# Note\n\n{content.hint}",
    ]
    markdown = _math("\n\n".join(section for section in sections if section))
    if _ADDRESSES_MODELS.search(markdown):
        raise RefusedError("Luogu's statement addresses language models")
    samples = sample_tests(
        [given for given, _ in data.problem.samples],
        [answer for _, answer in data.problem.samples],
    )
    limits = data.problem.limits
    return Page(
        statement=render(parse(markdown, "markdown"), title=title, samples=samples),
        samples=samples,
        time_seconds=max(limits.time) / 1000,
        memory_bytes=max(limits.memory) // 1000 * 2**20,
        judge=stated_judge(_math(content.format_o)),
    )


def _math(markdown: str) -> str:
    """``markdown`` with display math between ``$$``, and no spaces inside either or between
    math and the punctuation around it, as pandoc reads it."""
    unpadded = _PADDING.sub("", markdown)
    return _MATH.sub(
        lambda match: (
            f"$${match['display'].strip()}$$"
            if match["display"] is not None
            else f"${match['inline'].strip()}$"
        ),
        unpadded,
    )


class _Content(CamelModel):
    locale: str
    background: str | None = None
    description: str
    format_i: str
    format_o: str
    hint: str | None = None


class _Limits(CamelModel):
    time: tuple[int, ...]
    """Per test group, in milliseconds."""
    memory: tuple[int, ...]
    """Per test group, in kilobytes."""


class _Problem(CamelModel):
    content: _Content
    samples: tuple[tuple[str, str], ...]
    limits: _Limits


class _Data(CamelModel):
    problem: _Problem
    translations: dict[str, _Content] = Field(default_factory=dict[str, _Content])


class _Context(CamelModel):
    data: _Data
