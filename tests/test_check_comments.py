"""The comment check of ``tools/check_comments.py`` (ADR-0036)."""

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _load_check() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "check_comments", ROOT / "tools/check_comments.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check = _load_check()


@pytest.mark.parametrize(
    "source",
    [
        "x = 1  # noqa: E501\n",
        "x = f()  # type: ignore[misc]\n",
        "x = f()  # pyright: ignore[reportUnknownVariableType]\n",
        "if x:  # pragma: no cover\n    pass\n",
        "x = [1,2]  # fmt: skip\n",
        "#!/usr/bin/env python\nx = 1\n",
        'pattern = "a # b"\n',
        '"""A docstring with # in it."""\n',
    ],
)
def test_allows(source: str) -> None:
    assert list(check.comments(source)) == []


@pytest.mark.parametrize(
    ("source", "line"),
    [
        ("# explains x\nx = 1\n", 1),
        ("x = 1  # explains x\n", 1),
        ("x = 1\n#!/usr/bin/env python\n", 2),
        ("x = 1  # noqa-ish but not a directive\n", 1),
    ],
)
def test_flags(source: str, line: int) -> None:
    assert [found for found, _ in check.comments(source)] == [line]


def test_main_reports_files_with_comments(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "clean.py").write_text("x = 1  # noqa: F841\n")
    (tmp_path / "dirty.py").write_text("x = 1  # why\n")
    assert check.main([str(tmp_path)]) == 1
    assert f"{tmp_path / 'dirty.py'}:1: # why" in capsys.readouterr().out
    assert check.main([str(tmp_path / "clean.py")]) == 0
