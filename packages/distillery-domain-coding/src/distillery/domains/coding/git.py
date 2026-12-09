"""Sparse checkouts of a git repository at a fixed commit, for the sources kept in git (ADR-0049,
ADR-0057).

Only the paths asked for are checked out, and their files are fetched as they are checked out,
so a source reads a few files of a large repository without cloning it. A failing or
overlong git command raises ``SourceError``.
"""

import re
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Final

from pydantic import Field

from distillery.domains.coding.web import SourceError

type Revision = Annotated[str, Field(pattern=r"^([0-9a-f]{40}|[0-9a-f]{64})$")]
"""A commit's full object name, SHA-1 or SHA-256."""

type Repository = Annotated[str, Field(pattern=r"^(https|file)://")]
"""A repository's URL."""

_TIMEOUT_SECONDS: Final = 600


def checkout(directory: Path, repository: str, revision: str, paths: Sequence[str]) -> None:
    """Check out ``paths`` of ``repository`` at ``revision`` into ``directory``, which must be
    empty. A path is a pattern of ``git sparse-checkout``'s non-cone mode, such as ``/a/b/``
    for a directory or ``/a/b.json`` for a file."""
    commands = [
        ["init", "--quiet"],
        ["remote", "add", "origin", repository],
        ["sparse-checkout", "set", "--no-cone", *paths],
        ["fetch", "--quiet", "--depth=1", "--filter=blob:none", "origin", revision],
        ["checkout", "--quiet", "FETCH_HEAD"],
    ]
    for command in commands:
        git(directory, *command)


def check_out_files(directory: Path, files: Sequence[str]) -> None:
    """Check out ``files`` too, in the checkout in ``directory``: each a file's path from the
    repository's root, as it is, with no pattern."""
    if files:
        git(directory, "sparse-checkout", "add", *(_literal(file) for file in files))


def _literal(file: str) -> str:
    """The pattern that matches the file ``file`` and nothing else."""
    return "/" + re.sub(r"([*?\[\]\\!#])", r"\\\1", file.lstrip("/"))


def git(directory: Path, *arguments: str) -> str:
    """What the git command ``arguments`` writes, run in ``directory``, without surrounding
    whitespace."""
    try:
        done = subprocess.run(
            ["git", "-C", str(directory), *arguments],
            capture_output=True,
            text=True,
            check=True,
            timeout=_TIMEOUT_SECONDS,
        )
    except subprocess.CalledProcessError as error:
        raise SourceError(f"git {arguments[0]} failed: {error.stderr.strip()}") from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"git {arguments[0]} timed out") from None
    return done.stdout.strip()
