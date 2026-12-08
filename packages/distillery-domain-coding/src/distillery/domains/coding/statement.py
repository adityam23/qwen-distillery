"""LaTeX problem statements as Markdown, through pandoc (ADR-0042, ADR-0049).

A statement's decorative ``\\illustration`` is dropped. A figure in its body is replaced by its
caption and whatever text sits beside it, after a marker that a figure is not shown, and the
statement is flagged as having had one. The samples are appended as code blocks.
"""

import json
import re
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from pydantic import JsonValue

from distillery.domains.coding.records import Test

FIGURE_MARKER: Final = "Figure not shown."
"""What replaces each image, before the text that describes it."""

_SECTIONS: Final = {"Input": "Input", "Output": "Output"}
"""The problem package format's environments, and the heading each becomes."""

_PANDOC_OUTPUT: Final = "commonmark_x-attributes"


class StatementError(ValueError):
    """pandoc could not convert a statement."""


@dataclass(frozen=True)
class Statement:
    markdown: str
    figure: bool
    """The body had a figure, now described only by its caption."""


def to_markdown(tex: str, *, title: str, samples: Sequence[Test]) -> Statement:
    """The statement ``tex`` of the problem ``title`` as Markdown, with ``samples`` appended."""
    tex = strip_command(tex, "illustration", arguments=3)
    tex = strip_command(tex, "problemname", arguments=1)
    for environment, heading in _SECTIONS.items():
        tex = tex.replace(f"\\begin{{{environment}}}", f"\\section*{{{heading}}}")
        tex = tex.replace(f"\\end{{{environment}}}", "")
    document = json.loads(_pandoc(tex, "latex", "json"))
    figures = _Figures()
    document["blocks"] = figures.rewrite(document["blocks"])
    body = _pandoc(json.dumps(document), "json", _PANDOC_OUTPUT, "--shift-heading-level-by=1")
    parts = [f"# {title}", body.strip(), *_samples(samples)]
    return Statement(markdown="\n\n".join(parts) + "\n", figure=figures.found)


def strip_command(tex: str, name: str, *, arguments: int) -> str:
    """``tex`` without each use of the command ``\\name`` and its ``arguments`` brace groups."""
    pattern = re.compile(rf"\\{name}(?![A-Za-z])")
    while match := pattern.search(tex):
        end = match.end()
        for _ in range(arguments):
            end = _group_end(tex, end)
        tex = tex[: match.start()] + tex[end:]
    return tex


def _group_end(tex: str, start: int) -> int:
    """The index just past the brace group that starts, after any whitespace, at ``start``."""
    index = start
    while index < len(tex) and tex[index].isspace():
        index += 1
    if index >= len(tex) or tex[index] != "{":
        raise StatementError(f"expected an argument at offset {start}")
    depth = 0
    while index < len(tex):
        if tex[index] == "\\":
            index += 2
            continue
        if tex[index] == "{":
            depth += 1
        elif tex[index] == "}":
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    raise StatementError(f"unbalanced braces after offset {start}")


def _samples(samples: Sequence[Test]) -> list[str]:
    return [
        f"## Sample {number}\n\nInput:\n\n{_code(sample.input)}\n\n"
        f"Output:\n\n{_code(sample.answer)}"
        for number, sample in enumerate(samples, start=1)
    ]


def _code(text: str) -> str:
    fence = "```"
    while fence in text:
        fence += "`"
    return f"{fence}\n{text.rstrip(chr(10))}\n{fence}"


def _pandoc(source: str, reader: str, writer: str, *options: str) -> str:
    try:
        done = subprocess.run(
            ["pandoc", "--sandbox", "--from", reader, "--to", writer, "--wrap=none", *options],
            input=source,
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        )
    except subprocess.CalledProcessError as error:
        raise StatementError(f"pandoc failed: {error.stderr.strip()}") from None
    return done.stdout


class _Figures:
    """Rewrites a pandoc document's figures and images into text, noting whether it had any.

    A figure is replaced, wherever it sits, by its own blocks and then its caption's; an image
    by ``FIGURE_MARKER``. Divs, which layout environments such as ``minipage`` become, are
    replaced by their blocks."""

    def __init__(self) -> None:
        self.found = False

    def rewrite(self, node: JsonValue) -> JsonValue:
        if isinstance(node, list):
            rewritten: list[JsonValue] = []
            for item in node:
                kind = item.get("t") if isinstance(item, dict) else None
                if isinstance(item, dict) and kind == "Figure":
                    self.found = True
                    _, caption, content = _list(item["c"])
                    _, caption_blocks = _list(caption)
                    rewritten.extend(_list(self.rewrite(content)))
                    rewritten.extend(_list(self.rewrite(caption_blocks)))
                elif isinstance(item, dict) and kind == "Div":
                    _, content = _list(item["c"])
                    rewritten.extend(_list(self.rewrite(content)))
                else:
                    rewritten.append(self.rewrite(item))
            return rewritten
        if isinstance(node, dict):
            if node.get("t") == "Image":
                self.found = True
                return {"t": "Emph", "c": [{"t": "Str", "c": FIGURE_MARKER}]}
            return {key: self.rewrite(value) for key, value in node.items()}
        return node


def _list(value: JsonValue) -> list[JsonValue]:
    assert isinstance(value, list)
    return value
