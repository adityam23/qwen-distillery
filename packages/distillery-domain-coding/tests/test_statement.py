import pytest

from distillery.domains.coding.statement import (
    FIGURE_MARKER,
    StatementError,
    strip_command,
    to_markdown,
)
from distillery.domains.coding.testing import SAMPLE


def test_strips_a_command_with_nested_and_escaped_braces() -> None:
    tex = r"a \illustration{0.3}{x\{.png}{A {nested} caption} b \illustrationx{1}"
    assert strip_command(tex, "illustration", arguments=3) == r"a  b \illustrationx{1}"


@pytest.mark.parametrize("tex", [r"\problemname x", r"\problemname{unclosed"])
def test_refuses_a_command_without_its_arguments(tex: str) -> None:
    with pytest.raises(StatementError):
        strip_command(tex, "problemname", arguments=1)


def test_converts_sections_math_and_samples() -> None:
    tex = (
        "\\problemname{Ignored}\nAdd $a$ and \\emph{b}.\n"
        "\\begin{Input}\nTwo integers.\n\\end{Input}\n"
        "\\begin{Output}\nTheir sum.\n\\end{Output}\n"
    )
    statement = to_markdown(tex, title="Addition", samples=[SAMPLE])
    assert not statement.figure
    assert statement.markdown == (
        "# Addition\n\nAdd $a$ and *b*.\n\n## Input\n\nTwo integers.\n\n## Output\n\n"
        "Their sum.\n\n## Sample 1\n\nInput:\n\n```\n1 2\n```\n\nOutput:\n\n```\n3\n```\n"
    )


def test_replaces_a_figure_by_its_caption_and_side_text() -> None:
    tex = (
        "Before.\n\\begin{figure}\n\\begin{minipage}{0.5\\textwidth}\nBeside.\n"
        "\\end{minipage}\n\\includegraphics{x.png}\n\\caption{The caption.}\n\\end{figure}\n"
        "After \\includegraphics{y.png}.\n"
    )
    statement = to_markdown(tex, title="T", samples=[])
    assert statement.figure
    assert "Beside." in statement.markdown
    assert "The caption." in statement.markdown
    assert statement.markdown.count(FIGURE_MARKER) == 2
    assert "minipage" not in statement.markdown


def test_fences_samples_that_hold_backticks() -> None:
    sample = SAMPLE.model_copy(update={"input": "```\n"})
    markdown = to_markdown("x", title="T", samples=[sample]).markdown
    assert "````\n```\n````" in markdown


def test_a_pandoc_failure_raises() -> None:
    with pytest.raises(StatementError, match="pandoc failed"):
        to_markdown("\\begin{itemize}", title="T", samples=[])
