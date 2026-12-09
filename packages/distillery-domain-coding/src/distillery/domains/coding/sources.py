"""Where problems are collected from (ADR-0042, ADR-0049, ADR-0052, ADR-0056).

An ``ArchiveSource`` is an ICPC contest archive: one zip holding a zip per problem, with the
contest's ``problems.yaml`` and ``contest.yaml``, as the Delft contests publish them. A
``GitSource`` is a directory of ICPC problem packages in a git repository at a fixed commit, as
``mzuenni/kattis-export`` holds GCPC. A ``CodeforcesSource``, an ``AtCoderSource`` and a
``CodeChefSource`` are every contest of their site (``distillery.domains.coding.codeforces``,
``atcoder`` and ``codechef``), and each collects its problems itself.
"""

import subprocess
import zipfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Final, Literal

import httpx
from pydantic import Field

from distillery.core.api import FrozenModel
from distillery.domains.coding.atcoder import AtCoderSource
from distillery.domains.coding.codechef import CodeChefSource
from distillery.domains.coding.codeforces import CodeforcesSource
from distillery.domains.coding.files import FormatError, as_list, as_mapping, as_number, read_yaml
from distillery.domains.coding.icpc import SOURCE, Contest, problem_id_of, read_package
from distillery.domains.coding.records import Collected, Exclusion
from distillery.domains.coding.web import Robots, SourceError

_PACKAGE: Final = "problem.yaml"


class _IcpcSource(FrozenModel):
    """The ICPC problem packages of one contest."""

    contest: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    """The contest's name in problem ids."""
    difficulty: str

    @property
    def name(self) -> str:
        """The source's name, unique among a stage's sources."""
        return f"{SOURCE}-{self.contest}"


class ArchiveSource(_IcpcSource):
    """A contest archive zip at ``url``."""

    kind: Literal["archive"] = "archive"
    url: str = Field(pattern=r"^https://")


class GitSource(_IcpcSource):
    """The problem packages in ``path`` of ``repository`` at ``revision``."""

    kind: Literal["git"] = "git"
    repository: str = Field(pattern=r"^(https|file)://")
    revision: str = Field(pattern=r"^([0-9a-f]{40}|[0-9a-f]{64})$")
    path: str = Field(min_length=1)
    date: date
    """When the contest started: the repository does not say."""


type Source = Annotated[
    ArchiveSource | GitSource | CodeforcesSource | AtCoderSource | CodeChefSource,
    Field(discriminator="kind"),
]


@dataclass(frozen=True)
class Fetched:
    """A fetched contest and the directories of its problem packages."""

    contest: Contest
    packages: dict[str, Path]
    """Each problem's package directory, by the problem's short name."""


def collect(
    source: Source,
    directory: Path,
    client: httpx.Client,
    released_after: date,
    sleep: Callable[[float], None],
) -> Iterator[Collected]:
    """Each problem of ``source``, read one at a time in ``directory``, which must be empty.
    Problems of contests that started on or before ``released_after`` are excluded. When the
    source cannot be fetched, the last record is an exclusion under the source's name that says
    why."""
    try:
        if isinstance(source, ArchiveSource | GitSource):
            yield from _collect_packages(source, directory, client, released_after)
        else:
            yield from source.collect(client, released_after, sleep)
    except (SourceError, FormatError) as error:
        yield Exclusion(id=source.name, reason=f"source not fetched: {error}")


def fetch(source: ArchiveSource | GitSource, directory: Path, client: httpx.Client) -> Fetched:
    """Fetch ``source`` into ``directory``, which must be empty. Raises ``SourceError`` or
    ``FormatError``."""
    if isinstance(source, ArchiveSource):
        return _fetch_archive(source, directory, client)
    return _fetch_git(source, directory)


def _collect_packages(
    source: ArchiveSource | GitSource, directory: Path, client: httpx.Client, released_after: date
) -> Iterator[Collected]:
    fetched = fetch(source, directory, client)
    contest = fetched.contest
    for name, package in fetched.packages.items():
        if contest.date <= released_after:
            reason = f"contest started on {contest.date}, not after {released_after}"
            yield Exclusion(id=problem_id_of(contest, name), reason=reason)
        else:
            yield read_package(package, name, contest)


def _fetch_archive(source: ArchiveSource, directory: Path, client: httpx.Client) -> Fetched:
    Robots(source.url, client).check(source.url)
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
