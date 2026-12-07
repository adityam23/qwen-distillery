"""Fails on any ``#`` comment in the workspace's Python code other than a tool directive.

Comments go stale and mislead whoever reads them next (ADR-0036). What a reader needs to know
belongs in names and docstrings. Tool directives (``noqa``, ``type: ignore``, ``pyright:``,
``pragma:``, ``fmt:``, ``ruff:``) and a shebang on the first line are allowed.

Usage: ``uv run python tools/check_comments.py [PATH ...]``, by default the workspace's
``packages``, ``tests`` and ``tools``.
"""

import io
import re
import sys
import tokenize
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PATHS = (ROOT / "packages", ROOT / "tests", ROOT / "tools")
DIRECTIVE = re.compile(r"#\s*(noqa(?::|\s|$)|type:\s*ignore\b|pyright:|pragma:|fmt:|ruff:)")


def comments(source: str) -> Iterator[tuple[int, str]]:
    """The line and text of each comment in ``source`` that is not a directive."""
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.COMMENT or DIRECTIVE.match(token.string):
            continue
        if token.start[0] == 1 and token.string.startswith("#!"):
            continue
        yield token.start[0], token.string


def python_files(paths: list[Path]) -> Iterator[Path]:
    for path in paths:
        if path.is_file():
            yield path
            continue
        for file in sorted(path.rglob("*.py")):
            if ".venv" not in file.parts:
                yield file


def main(argv: list[str]) -> int:
    paths = [Path(arg) for arg in argv] or list(DEFAULT_PATHS)
    found = [
        f"{file}:{line}: {text}"
        for file in python_files(paths)
        for line, text in comments(file.read_text())
    ]
    for entry in found:
        print(entry)
    if found:
        print(f"{len(found)} code comment(s); put what they say in a name or docstring")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
