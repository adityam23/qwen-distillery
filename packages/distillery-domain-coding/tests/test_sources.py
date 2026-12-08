import io
import subprocess
import zipfile
from datetime import date
from pathlib import Path

import pytest

from distillery.domains.coding.files import FormatError
from distillery.domains.coding.layout import SHARD_SIZE, SetFiles, Subsets
from distillery.domains.coding.records import Exclusion, Problem
from distillery.domains.coding.sources import (
    ArchiveSource,
    GitSource,
    SourceError,
    fetch,
    http_client,
)
from distillery.domains.coding.testing import (
    CONTEST_DATE,
    TESTS,
    Package,
    archive_client,
    contest_archive,
    sample_problem,
)

ARCHIVE = ArchiveSource(
    url="https://example.org/archive/fpc/solutions.zip", contest="fpc2026", difficulty="easy"
)


def test_set_files_round_trip_in_shards(tmp_path: Path) -> None:
    files = SetFiles(tmp_path)
    problems = [sample_problem(f"p{number:04d}") for number in range(SHARD_SIZE + 1)]
    files.write_problems(problems)
    files.write_tests("p0000", TESTS)
    files.write_excluded([Exclusion(id="gone", reason="why")])
    files.write_subsets(Subsets(seed=1, fixed=("p0000",), intermediate=()))
    assert len(list((tmp_path / "problems").iterdir())) == 2
    assert list(files.read_problems(Problem)) == problems
    assert tuple(files.read_tests("p0000")) == TESTS
    assert list(files.read_excluded()) == [Exclusion(id="gone", reason="why")]
    assert files.read_subsets() == Subsets(seed=1, fixed=("p0000",), intermediate=())


def test_an_empty_set_has_one_empty_shard(tmp_path: Path) -> None:
    SetFiles(tmp_path).write_problems([])
    assert list(SetFiles(tmp_path).read_problems(Problem)) == []


def test_fetches_a_contest_archive(tmp_path: Path) -> None:
    archive = contest_archive([Package(name="addition"), Package(name="sum")])
    fetched = fetch(ARCHIVE, tmp_path, archive_client({ARCHIVE.url: archive}))
    assert fetched.contest.date == CONTEST_DATE
    assert fetched.contest.time_limits == {"addition": 2.0, "sum": 2.0}
    assert sorted(fetched.packages) == ["addition", "sum"]
    assert all((path / "problem.yaml").is_file() for path in fetched.packages.values())


def test_refuses_what_robots_txt_disallows(tmp_path: Path) -> None:
    client = archive_client(
        {ARCHIVE.url: contest_archive([])}, robots="User-agent: *\nDisallow: /archive/\n"
    )
    with pytest.raises(SourceError, match="does not allow"):
        fetch(ARCHIVE, tmp_path, client)


def test_a_failed_download_raises(tmp_path: Path) -> None:
    with pytest.raises(SourceError, match="cannot download"):
        fetch(ARCHIVE, tmp_path, archive_client({}))


def test_an_archive_that_is_not_a_zip_raises(tmp_path: Path) -> None:
    with pytest.raises(SourceError, match="is not a zip"):
        fetch(ARCHIVE, tmp_path, archive_client({ARCHIVE.url: b"not a zip"}))


def test_an_archive_without_a_start_time_raises(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("contest.yaml", "name: x\n")
    with pytest.raises(FormatError, match="no start_time"):
        fetch(ARCHIVE, tmp_path, archive_client({ARCHIVE.url: buffer.getvalue()}))


def test_the_http_client_names_itself() -> None:
    with http_client() as client:
        assert client.headers["User-Agent"] == "qwen-distillery"


def _git(directory: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(directory), *arguments], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def test_fetches_packages_from_a_git_repository(tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    Package(name="addition", legacy=True).write(repository / "gcpc2026" / "addition")
    Package(name="other", legacy=True).write(repository / "nwerc2026" / "other")
    _git(tmp_path, "init", "--quiet", str(repository))
    for setting in ("uploadpack.allowFilter", "uploadpack.allowAnySHA1InWant"):
        _git(repository, "config", setting, "true")
    _git(repository, "add", ".")
    _git(repository, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "--quiet", "-m", "x")
    source = GitSource(
        repository=repository.as_uri(),
        revision=_git(repository, "rev-parse", "HEAD"),
        path="gcpc2026",
        contest="gcpc2026",
        difficulty="medium-hard",
        date=date(2026, 6, 20),
    )
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    fetched = fetch(source, checkout, archive_client({}))
    assert fetched.contest.date == date(2026, 6, 20)
    assert fetched.contest.time_limits == {}
    assert list(fetched.packages) == ["addition"]
    assert not (checkout / "nwerc2026").exists()


def test_a_missing_git_revision_raises(tmp_path: Path) -> None:
    source = GitSource(
        repository=(tmp_path / "nowhere").as_uri(),
        revision="0" * 40,
        path="x",
        contest="x",
        difficulty="easy",
        date=date(2026, 6, 20),
    )
    with pytest.raises(SourceError, match="git fetch failed"):
        fetch(source, tmp_path, archive_client({}))
