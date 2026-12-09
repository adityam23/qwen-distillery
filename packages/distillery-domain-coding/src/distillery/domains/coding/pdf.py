"""Statements read from PDF files (ADR-0058).

A PDF is read with pdfminer.six into its text lines and images, in reading order, each with
where it is on its page. A line holds one fragment for each run of text pdfminer finds on it,
so a table row has one per cell. Text set smaller and raised or lowered, such as the ``i`` of
``A_i`` or the ``9`` of ``10^9``, is written as math with the word before it. An image that
starts right of the page's middle, with text beside it, is an illustration rather than a figure,
and is dropped, as an ICPC statement's illustration is.

``markdown`` writes lines as Markdown: a bold line set larger than the body is a level 1 heading,
a line of several fragments or in a monospaced font starts a code block that keeps its columns,
as do the indented lines after it, a line further from the one before than lines usually are
starts a paragraph, and an image becomes an image, which ``statement.render`` turns into the
figure marker.
"""

import itertools
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from pdfminer.high_level import extract_pages
from pdfminer.layout import LAParams, LTChar, LTComponent, LTImage, LTItem, LTTextLine
from pdfminer.pdfexceptions import PDFException
from pdfminer.psexceptions import PSException

from distillery.domains.coding.files import FormatError

_SCRIPT: Final = 0.85
"""A character set this much smaller than its line's largest is a sub- or superscript."""
_PARAGRAPH: Final = 1.4
"""A line this many usual line spacings below the one before starts a paragraph."""
_HEADING: Final = 1.1
"""A bold line set this much larger than the body is a heading."""
_ESCAPED: Final = re.compile(r"([\\`*_{}\[\]<>()#+\-.!|~$&^])")
_ESCAPE: Final = re.compile(r"\\(.)")
_WORD: Final = re.compile(r"[\w.]*\w$")


@dataclass(frozen=True)
class Fragment:
    """A run of text on a line."""

    left: float
    text: str
    """Markdown: prose escaped, sub- and superscripts as math."""
    size: float
    bold: bool
    monospaced: bool


@dataclass(frozen=True)
class Line:
    """A line of text, as the fragments on it, left to right."""

    page: int
    top: float
    """Points from the bottom of the page to the top of the line."""
    height: float
    fragments: tuple[Fragment, ...]

    @property
    def text(self) -> str:
        """The line as Markdown."""
        return " ".join(fragment.text for fragment in self.fragments)

    @property
    def plain(self) -> str:
        """The line's text without Markdown's escapes."""
        return _ESCAPE.sub(r"\1", self.text)


@dataclass(frozen=True)
class Image:
    """An image, where its top is."""

    page: int
    top: float


type Item = Line | Image


def read(path: Path) -> list[Item]:
    """The lines and figures of the PDF at ``path``, page by page, top to bottom. Raises
    ``FormatError`` when it is not a PDF pdfminer reads."""
    items: list[Item] = []
    try:
        for number, page in enumerate(extract_pages(path, laparams=LAParams()), start=1):
            lines = sorted(_text_lines(page), key=lambda line: (-line.y1, line.x0))
            items.extend(_joined(number, lines))
            items.extend(
                Image(page=number, top=image.y1)
                for image in _images(page)
                if image.x0 < page.width / 2
            )
    except (PDFException, PSException) as error:
        raise FormatError(f"{path.name} is not a PDF that can be read: {error}") from None
    return sorted(items, key=lambda item: (item.page, -item.top))


def markdown(lines: Iterable[Item]) -> str:
    """``lines`` as Markdown."""
    items = list(lines)
    texts = [item for item in items if isinstance(item, Line)]
    if not texts:
        return ""
    body = Counter(f.size for line in texts for f in line.fragments).most_common(1)[0][0]
    spacing = _spacing(texts)
    margin = min(line.fragments[0].left for line in texts)
    blocks: list[str] = []
    paragraph: list[str] = []
    table: list[Line] = []
    before: Item | None = None

    def flush() -> None:
        if paragraph:
            blocks.append(" ".join(paragraph))
            paragraph.clear()
        if table:
            blocks.append(_code(table, body))
            table.clear()

    for item in items:
        if isinstance(item, Image):
            flush()
            blocks.append("![](figure)")
        elif _is_heading(item, body):
            flush()
            blocks.append(f"# {item.text}")
        elif _is_tabular(item) or (table and item.fragments[0].left > margin + body):
            if paragraph:
                flush()
            table.append(item)
        else:
            if table or (
                isinstance(before, Line)
                and before.page == item.page
                and before.top - item.top > _PARAGRAPH * spacing
            ):
                flush()
            paragraph.append(item.text)
        before = item
    flush()
    return "\n\n".join(blocks) + "\n"


def _text_lines(item: LTItem) -> Iterator[LTTextLine]:
    if isinstance(item, LTTextLine):
        yield item
    elif isinstance(item, Iterable):
        for child in item:  # pyright: ignore[reportUnknownVariableType]
            yield from _text_lines(child)  # pyright: ignore[reportUnknownArgumentType]


def _images(item: LTItem) -> Iterator[LTImage]:
    if isinstance(item, LTImage):
        yield item
    elif isinstance(item, Iterable) and not isinstance(item, LTTextLine):
        for child in item:  # pyright: ignore[reportUnknownVariableType]
            yield from _images(child)  # pyright: ignore[reportUnknownArgumentType]


def _joined(page: int, lines: Sequence[LTTextLine]) -> Iterator[Line]:
    """``lines`` as ``Line``s, those whose middles are level with each other's joined, without
    those that hold no characters."""
    rows: list[list[LTTextLine]] = []
    for line in lines:
        if rows and rows[-1][0].y0 <= (line.y0 + line.y1) / 2 <= rows[-1][0].y1:
            rows[-1].append(line)
        else:
            rows.append([line])
    for row in rows:
        fragments = [
            fragment
            for line in sorted(row, key=lambda line: line.x0)
            if (fragment := _fragment(line)) is not None
        ]
        if fragments:
            yield _line(page, row, fragments)


def _line(page: int, row: Sequence[LTTextLine], fragments: Sequence[Fragment]) -> Line:
    return Line(
        page=page,
        top=max(line.y1 for line in row),
        height=max(line.height for line in row),
        fragments=tuple(fragments),
    )


def _fragment(line: LTTextLine) -> Fragment | None:
    characters = [item for item in line if isinstance(item, LTChar)]
    if not characters:
        return None
    size = max(character.size for character in characters)
    middles = [_middle(c) for c in characters if c.size >= _SCRIPT * size]
    middle = sorted(middles)[len(middles) // 2]
    text = ""
    script: list[str] = []
    kind = ""
    for item in line:
        written = item.get_text().replace("\n", "")
        marker = ""
        if isinstance(item, LTChar) and item.size < _SCRIPT * size:
            marker = "^" if _middle(item) > middle else "_"
        if marker != kind and script:
            text = _with_script(text, kind, "".join(script))
            script = []
        kind = marker
        if marker:
            script.append(written)
        else:
            text += _ESCAPED.sub(r"\\\1", written)
    if script:
        text = _with_script(text, kind, "".join(script))
    fonts = [character.fontname.lower() for character in characters]
    return Fragment(
        left=line.x0,
        text=text.strip(),
        size=round(size, 1),
        bold=sum("bold" in font for font in fonts) * 2 > len(fonts),
        monospaced=sum("mono" in font for font in fonts) * 2 > len(fonts),
    )


def _middle(item: LTComponent) -> float:
    return (item.y0 + item.y1) / 2


def _with_script(text: str, marker: str, script: str) -> str:
    """``text`` with its last word written as math with ``script`` after ``marker``."""
    word = _WORD.search(text)
    base = "" if word is None else word[0].replace("\\", "")
    start = len(text) if word is None else word.start()
    return f"{text[:start]}${base}{marker}{{{script.strip()}}}$"


def _spacing(lines: Sequence[Line]) -> float:
    """The usual distance between the tops of a line and the next."""
    gaps = [
        round(before.top - after.top, 1)
        for before, after in itertools.pairwise(lines)
        if before.page == after.page and before.top > after.top
    ]
    return Counter(gaps).most_common(1)[0][0] if gaps else 0.0


def _is_heading(line: Line, body: float) -> bool:
    first = line.fragments[0]
    return len(line.fragments) == 1 and first.bold and first.size >= _HEADING * body


def _is_tabular(line: Line) -> bool:
    return len(line.fragments) > 1 or any(fragment.monospaced for fragment in line.fragments)


def _code(rows: Sequence[Line], body: float) -> str:
    """``rows`` as a code block, each fragment in the column its left edge is at."""
    width = body / 2
    left = min(row.fragments[0].left for row in rows)
    written: list[str] = []
    for row in rows:
        text = ""
        for fragment in row.fragments:
            column = round((fragment.left - left) / width)
            text += " " * max(column - len(text), 1 if text else 0)
            text += fragment.text.replace("\\", "")
        written.append(text.rstrip())
    fence = "```"
    while any(fence in row for row in written):
        fence += "`"
    return f"{fence}\n" + "\n".join(written) + f"\n{fence}"
