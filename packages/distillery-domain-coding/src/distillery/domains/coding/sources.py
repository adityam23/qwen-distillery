"""Where problems are collected from (ADR-0042, ADR-0049, ADR-0052, ADR-0056, ADR-0057,
ADR-0058).

An ``ArchiveSource`` is an ICPC contest archive: one zip holding a zip per problem, with the
contest's ``problems.yaml`` and ``contest.yaml``, as the Delft contests publish them. A
``GitSource`` is a directory of ICPC problem packages in a git repository at a fixed commit, as
``mzuenni/kattis-export`` holds GCPC. A ``CodeforcesSource``, an ``AtCoderSource``, a
``CodeChefSource``, a ``CociSource`` and a ``UsacoSource`` are every contest of their site
(``distillery.domains.coding.codeforces``, ``atcoder``, ``codechef``, ``coci`` and ``usaco``).
A ``LeetCodeSource`` is every LeetCode contest, as doocs/leetcode keeps it at a fixed commit
(``distillery.domains.coding.leetcode``). Every source collects its problems itself, with the
same ``Fetching``.
"""

from abc import abstractmethod
from collections.abc import Callable, Container, Iterator, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Any, Final, Literal, override

import httpx
from pydantic import Field

from distillery.core.api import FrozenModel
from distillery.domains.coding.atcoder import AtCoderSource
from distillery.domains.coding.coci import CociSource
from distillery.domains.coding.codechef import CodeChefSource
from distillery.domains.coding.codeforces import CodeforcesSource
from distillery.domains.coding.contest_sites import Found, Unread
from distillery.domains.coding.files import (
    FormatError,
    as_list,
    as_mapping,
    as_number,
    extract,
    read_yaml,
)
from distillery.domains.coding.git import Repository, Revision, checkout
from distillery.domains.coding.icpc import SOURCE, Contest, problem_id_of, read_package
from distillery.domains.coding.leetcode import LeetCodeSource
from distillery.domains.coding.records import Collected, Exclusion
from distillery.domains.coding.usaco import UsacoSource
from distillery.domains.coding.web import Fetching, SourceError

_PACKAGE: Final = "problem.yaml"


@dataclass(frozen=True)
class Fetched:
    """A fetched contest and the directories of its problem packages."""

    contest: Contest
    packages: dict[str, Path]
    """Each problem's package directory, by the problem's short name."""


class _IcpcSource(FrozenModel):
    """The ICPC problem packages of one contest."""

    contest: str = Field(pattern=r"^[a-z0-9][a-z0-9_.-]*$")
    """The contest's name in problem ids."""
    difficulty: str

    @property
    def name(self) -> str:
        """The source's name, unique among a stage's sources."""
        return f"{SOURCE}-{self.contest}"

    def collect(self, fetching: Fetching) -> Iterator[Collected]:
        """Each problem of the contest, or its exclusion when the contest started on or before
        the release. Raises ``SourceError`` or ``FormatError`` when the contest cannot be
        fetched."""
        fetched = self.fetch(fetching)
        contest = fetched.contest
        released_after = fetching.released_after
        for name, package in fetched.packages.items():
            if contest.date <= released_after:
                reason = f"contest started on {contest.date}, not after {released_after}"
                yield Exclusion(id=problem_id_of(contest, name), reason=reason)
            else:
                yield read_package(package, name, contest)

    @abstractmethod
    def fetch(self, fetching: Fetching) -> Fetched:
        """Fetch the contest into the fetching's directory, which must be empty. Raises
        ``SourceError`` or ``FormatError``."""


class ArchiveSource(_IcpcSource):
    """A contest archive zip at ``url``."""

    kind: Literal["archive"] = "archive"
    url: str = Field(pattern=r"^https://")

    @override
    def fetch(self, fetching: Fetching) -> Fetched:
        directory = fetching.directory
        archive = directory / "archive.zip"
        fetching.site(self.url).download(self.url, archive)
        contents = directory / "contents"
        extract(archive, contents)
        contest_yaml = as_mapping(read_yaml(contents / "contest.yaml"))
        if "start_time" not in contest_yaml:
            raise FormatError("contest.yaml has no start_time")
        started = contest_yaml["start_time"]
        listed = _problem_list(contents)
        contest = Contest(
            name=self.contest,
            date=started.date() if isinstance(started, datetime) else _date(str(started)),
            difficulty=self.difficulty,
            time_limits=_time_limits(listed),
        )
        packages: dict[str, Path] = {}
        for name in sorted(_short_name(problem) for problem in listed):
            extracted = directory / "problems" / name
            extract(contents / f"{name}.zip", extracted)
            packages[name] = _package_root(extracted)
        return Fetched(contest=contest, packages=packages)


class GitSource(_IcpcSource):
    """The problem packages in ``path`` of ``repository`` at ``revision``."""

    kind: Literal["git"] = "git"
    repository: Repository
    revision: Revision
    path: str = Field(min_length=1)
    date: date
    """When the contest started: the repository does not say."""

    @override
    def fetch(self, fetching: Fetching) -> Fetched:
        directory = fetching.directory
        checkout(directory, self.repository, self.revision, [f"/{self.path.strip('/')}/"])
        root = directory / self.path
        if not root.is_dir():
            raise SourceError(f"{self.path} is not a directory at {self.revision}")
        limits = _time_limits(_problem_list(root)) if (root / "problems.yaml").is_file() else {}
        contest = Contest(
            name=self.contest, date=self.date, difficulty=self.difficulty, time_limits=limits
        )
        packages = {path.parent.name: path.parent for path in sorted(root.glob(f"*/{_PACKAGE}"))}
        return Fetched(contest=contest, packages=packages)


type Source = Annotated[
    ArchiveSource
    | GitSource
    | CodeforcesSource
    | AtCoderSource
    | CodeChefSource
    | LeetCodeSource
    | CociSource
    | UsacoSource,
    Field(discriminator="kind"),
]


def collect(
    source: Source,
    directory: Path,
    client: httpx.Client,
    released_after: date,
    sleep: Callable[[float], None],
    done: Container[str],
) -> Iterator[Collected]:
    """Each problem of ``source`` whose id is not in ``done``, read one at a time in
    ``directory``, which must be empty; a problem in ``done`` is not fetched. Problems of
    contests that started on or before ``released_after`` are excluded. When the source cannot
    be fetched, the last record is an exclusion under the source's name that says why."""
    fetching = Fetching(
        directory=directory, client=client, sleep=sleep, released_after=released_after
    )
    try:
        for found in source.collect(fetching):
            if _found_id(found) not in done:
                yield found.read() if isinstance(found, Unread) else found
    except (SourceError, FormatError) as error:
        if source.name not in done:
            yield Exclusion(id=source.name, reason=f"source not fetched: {error}")


def _found_id(found: Found) -> str:
    if isinstance(found, tuple):
        return found[0].id
    return found.id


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
