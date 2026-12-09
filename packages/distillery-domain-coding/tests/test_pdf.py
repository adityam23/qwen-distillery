from pathlib import Path

import pytest

from distillery.domains.coding.files import FormatError
from distillery.domains.coding.pdf import Image, Line, markdown, read
from distillery.domains.coding.testing import PdfImage, PdfItem, PdfText, pdf_document


def _read(tmp_path: Path, *pages: list[PdfItem]) -> list[Line | Image]:
    path = tmp_path / "statement.pdf"
    path.write_bytes(pdf_document(pages))
    return read(path)


def _texts(items: list[Line | Image]) -> list[str]:
    return [item.text if isinstance(item, Line) else "image" for item in items]


def test_reads_lines_top_to_bottom_page_by_page(tmp_path: Path) -> None:
    items = _read(
        tmp_path,
        [PdfText(71, 600, "second"), PdfText(71, 700, "first")],
        [PdfText(71, 700, "third")],
    )
    assert _texts(items) == ["first", "second", "third"]
    assert [item.page for item in items] == [1, 1, 2]


def test_joins_text_level_with_each_other_into_one_line(tmp_path: Path) -> None:
    [line] = _read(tmp_path, [PdfText(300, 700, "right"), PdfText(71, 700, "left", font="bold")])
    assert isinstance(line, Line)
    assert [(fragment.text, fragment.bold) for fragment in line.fragments] == [
        ("left", True),
        ("right", False),
    ]


def test_writes_sub_and_superscripts_as_math(tmp_path: Path) -> None:
    items = _read(
        tmp_path,
        [
            PdfText(71, 700, "up to 10", script="9"),
            PdfText(71, 680, "each A", script="i", rise=-2),
        ],
    )
    assert _texts(items) == ["up to $10^{9}$", "each $A_{i}$"]


def test_escapes_markdown_and_unescapes_plain_text(tmp_path: Path) -> None:
    [line] = _read(tmp_path, [PdfText(71, 700, "Print A+B.")])
    assert isinstance(line, Line)
    assert (line.text, line.plain) == ("Print A\\+B\\.", "Print A+B.")


def test_drops_images_right_of_the_middle_of_the_page(tmp_path: Path) -> None:
    items = _read(tmp_path, [PdfImage(400, 700), PdfImage(119, 600), PdfText(71, 750, "text")])
    assert _texts(items) == ["text", "image"]


def test_writes_headings_paragraphs_code_and_figures(tmp_path: Path) -> None:
    items = _read(
        tmp_path,
        [
            PdfText(71, 760, "Input", 12, "bold"),
            PdfText(71, 744, "The first line"),
            PdfText(71, 732, "goes on."),
            PdfText(71, 700, "A new paragraph."),
            PdfText(71, 688, "n", font="mono"),
            PdfText(120, 688, "m", font="mono"),
            PdfText(90, 676, "indented"),
            PdfImage(100, 600),
            PdfText(71, 580, "After."),
        ],
    )
    assert markdown(items) == (
        "# Input\n\nThe first line goes on\\.\n\nA new paragraph\\.\n\n"
        "```\nn         m\n    indented\n```\n\n![](figure)\n\nAfter\\.\n"
    )


def test_writes_nothing_without_lines() -> None:
    assert markdown([]) == ""


def test_a_file_that_is_not_a_pdf_raises(tmp_path: Path) -> None:
    path = tmp_path / "statement.pdf"
    path.write_text("not a PDF")
    with pytest.raises(FormatError, match="is not a PDF"):
        read(path)
