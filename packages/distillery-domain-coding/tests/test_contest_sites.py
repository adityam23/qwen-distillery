from pathlib import Path

import pytest

from distillery.domains.coding.contest_sites import accepts_any_answer, published_tests
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.records import Test


@pytest.mark.parametrize(
    ("statement", "accepts"),
    [
        ("If there are multiple solutions, print any of them.", True),
        ("If several valid answers exist, output any one.", True),
        ("If there is more than one correct answer, you may write any.", True),
        ("Print the answer modulo 10^9+7.", False),
        ("There are multiple test cases. Print any number of spaces.", False),
    ],
)
def test_sees_statements_that_accept_any_answer(statement: str, accepts: bool) -> None:
    assert accepts_any_answer(statement) is accepts


def _named(file: str) -> tuple[str, str] | None:
    stem, _, kind = file.partition(".")
    return (f"secret/{stem}", f"{stem}.ans") if kind == "in" else None


def _write(directory: Path, files: dict[str, str]) -> Path:
    directory.mkdir()
    for name, content in files.items():
        (directory / name).write_text(content)
    return directory


def test_reads_published_tests_in_natural_order(tmp_path: Path) -> None:
    files = {"10.in": "c\n", "10.ans": "C\n", "2.in": "b\n", "2.ans": "B\n", "notes.txt": ""}
    assert published_tests(_write(tmp_path / "tests", files), _named) == [
        Test(name="secret/2", input="b\n", answer="B\n"),
        Test(name="secret/10", input="c\n", answer="C\n"),
    ]


@pytest.mark.parametrize(
    ("files", "match"),
    [
        (None, "no test data for the problem"),
        ({"notes.txt": ""}, "no tests in the problem's test data"),
        ({"1.in": "a\n"}, "missing 1.ans"),
    ],
)
def test_refuses_test_data_without_tests_or_answers(
    tmp_path: Path, files: dict[str, str] | None, match: str
) -> None:
    directory = tmp_path / "tests"
    if files is not None:
        _write(directory, files)
    with pytest.raises(FormatError, match=match):
        published_tests(directory, _named)
