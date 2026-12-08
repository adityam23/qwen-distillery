"""Where ICPC problem packages are fetched from (ADR-0042, ADR-0049).

An ``ArchiveSource`` is a contest archive: one zip holding a zip per problem, with the contest's
``problems.yaml`` and ``contest.yaml``, as the Delft contests publish them. A ``GitSource`` is a
directory of problem packages in a git repository at a fixed commit, as ``mzuenni/kattis-export``
holds GCPC. Fetching is polite: one request at a time, under a generic user agent, and only where
the site's ``robots.txt`` allows it.
"""

import subprocess
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Final, Literal
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx
from pydantic import Field

from distillery.core.api import FrozenModel
from distillery.domains.coding.files import FormatError, as_list, as_mapping, as_number, read_yaml
from distillery.domains.coding.icpc import Contest

USER_AGENT: Final = "qwen-distillery"
_TIMEOUT: Final = httpx.Timeout(30.0, read=300.0)
_PACKAGE: Final = "problem.yaml"


class SourceError(RuntimeError):
    """A source could not be fetched; the message says why. A source whose files do not hold
    what they should raises ``FormatError``."""


class ArchiveSource(FrozenModel):
    """A contest archive zip at ``url``."""

    kind: Literal["archive"] = "archive"
    url: str = Field(pattern=r"^https://")
    contest: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    """The contest's name in problem ids."""
    difficulty: str


class GitSource(FrozenModel):
    """The problem packages in ``path`` of ``repository`` at ``revision``."""

    kind: Literal["git"] = "git"
    repository: str = Field(pattern=r"^(https|file)://")
    revision: str = Field(pattern=r"^([0-9a-f]{40}|[0-9a-f]{64})$")
    path: str = Field(min_length=1)
    contest: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    """The contest's name in problem ids."""
    difficulty: str
    date: date
    """When the contest started: the repository does not say."""


type Source = Annotated[ArchiveSource | GitSource, Field(discriminator="kind")]


@dataclass(frozen=True)
class Fetched:
    """A fetched contest and the directories of its problem packages."""

    contest: Contest
    packages: dict[str, Path]
    """Each problem's package directory, by the problem's short name."""


def fetch(source: Source, directory: Path, client: httpx.Client) -> Fetched:
    """Fetch ``source`` into ``directory``, which must be empty. Raises ``SourceError`` or
    ``FormatError``."""
    if isinstance(source, ArchiveSource):
        return _fetch_archive(source, directory, client)
    return _fetch_git(source, directory)


def http_client() -> httpx.Client:
    """The client sources are fetched with."""
    return httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=_TIMEOUT, follow_redirects=True)


def _fetch_archive(source: ArchiveSource, directory: Path, client: httpx.Client) -> Fetched:
    _check_robots(source.url, client)
    archive = directory / "archive.zip"
    try:
        with client.stream("GET", source.url) as response:
            response.raise_for_status()
            with archive.open("wb") as file:
                for chunk in response.iter_bytes():
                    file.write(chunk)
    except httpx.HTTPError as error:
        raise SourceError(f"cannot download {source.url}: {error}") from None
    contents = directory / "contents"
    _extract(archive, contents)
    contest_yaml = as_mapping(read_yaml(contents / "contest.yaml"))
    if "start_time" not in contest_yaml:
        raise FormatError("contest.yaml has no start_time")
    started = contest_yaml["start_time"]
    listed = _problem_list(contents)
    contest = Contest(
        name=source.contest,
        date=started.date() if isinstance(started, datetime) else _date(str(started)),
        difficulty=source.difficulty,
        time_limits=_time_limits(listed),
    )
    packages: dict[str, Path] = {}
    for name in sorted(_short_name(problem) for problem in listed):
        extracted = directory / "problems" / name
        _extract(contents / f"{name}.zip", extracted)
        packages[name] = _package_root(extracted)
    return Fetched(contest=contest, packages=packages)


def _fetch_git(source: GitSource, directory: Path) -> Fetched:
    commands = [
        ["init", "--quiet"],
        ["remote", "add", "origin", source.repository],
        ["sparse-checkout", "set", "--no-cone", f"/{source.path.strip('/')}/"],
        ["fetch", "--quiet", "--depth=1", "--filter=blob:none", "origin", source.revision],
        ["checkout", "--quiet", "FETCH_HEAD"],
    ]
    for command in commands:
        _git(directory, command)
    root = directory / source.path
    if not root.is_dir():
        raise SourceError(f"{source.path} is not a directory at {source.revision}")
    limits = _time_limits(_problem_list(root)) if (root / "problems.yaml").is_file() else {}
    contest = Contest(
        name=source.contest, date=source.date, difficulty=source.difficulty, time_limits=limits
    )
    packages = {path.parent.name: path.parent for path in sorted(root.glob(f"*/{_PACKAGE}"))}
    return Fetched(contest=contest, packages=packages)


def _git(directory: Path, arguments: list[str]) -> None:
    try:
        subprocess.run(
            ["git", "-C", str(directory), *arguments],
            capture_output=True,
            text=True,
            check=True,
            timeout=600,
        )
    except subprocess.CalledProcessError as error:
        raise SourceError(f"git {arguments[0]} failed: {error.stderr.strip()}") from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"git {arguments[0]} timed out") from None


def _check_robots(url: str, client: httpx.Client) -> None:
    robots_url = urljoin(url, "/robots.txt")
    try:
        response = client.get(robots_url)
    except httpx.HTTPError as error:
        raise SourceError(f"cannot read {robots_url}: {error}") from None
    if response.status_code >= 400:
        return
    robots = RobotFileParser()
    robots.parse(response.text.splitlines())
    if not robots.can_fetch(USER_AGENT, url):
        raise SourceError(f"{robots_url} does not allow fetching {url}")


def _extract(archive: Path, destination: Path) -> None:
    """Extract ``archive``; ``zipfile`` keeps every member inside ``destination``."""
    try:
        with zipfile.ZipFile(archive) as opened:
            opened.extractall(destination)
    except zipfile.BadZipFile as error:
        raise SourceError(f"{archive.name} is not a zip: {error}") from None


def _package_root(extracted: Path) -> Path:
    """The package directory in ``extracted``: itself, or its one subdirectory that holds a
    package, as when the zip held the package in a directory of its own."""
    nested = [path for path in extracted.iterdir() if (path / _PACKAGE).is_file()]
    if (extracted / _PACKAGE).is_file() or len(nested) != 1:
        return extracted
    return nested[0]


def _problem_list(directory: Path) -> list[Mapping[str, Any]]:
    """The entries of the contest's ``problems.yaml`` in ``directory``."""
    return [as_mapping(entry) for entry in as_list(read_yaml(directory / "problems.yaml"))]


def _short_name(problem: Mapping[str, Any]) -> str:
    name = problem.get("id", problem.get("short-name"))
    if not isinstance(name, str) or not name or "/" in name or name.startswith("."):
        raise FormatError(f"problems.yaml names a problem {name!r}")
    return name


def _time_limits(problems: list[Mapping[str, Any]]) -> dict[str, float]:
    """The time limit of each problem that states one, by its short name."""
    return {
        _short_name(problem): as_number(problem["time_limit"])
        for problem in problems
        if "time_limit" in problem
    }


def _date(text: str) -> date:
    try:
        return datetime.fromisoformat(text).date()
    except ValueError:
        raise FormatError(f"{text!r} is not a date") from None
