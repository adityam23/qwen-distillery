"""Training problems from the ``open-r1/codeforces`` Hub dataset (CC BY 4.0), at a fixed commit
(ADR-0070).

Its ``verifiable`` training files hold Codeforces problems with their statements, official tests
and, for problems that accept several answers, a Python checker; one file per contest holds the
tests generated for its problems. Only the training files are read, never the dataset's test
split.

The problem files are read in place, a column and a row group at a time: first the columns that
choose a problem, for every problem, then the rest only for the row groups of the chosen ones.
A contest's generated tests are one row group, so the whole file of each chosen problem's contest
is read, tens of megabytes each.
"""

from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, BinaryIO, Final, Protocol, cast

import pyarrow.parquet as pq  # pyright: ignore[reportMissingTypeStubs]

from distillery.domains.coding.codeforces import DIFFICULTIES
from distillery.domains.coding.contest_sites import difficulty, sample_tests
from distillery.domains.coding.files import FormatError
from distillery.domains.coding.records import (
    CheckerJudge,
    DefaultJudge,
    Exclusion,
    Problem,
    Test,
    TestKind,
)
from distillery.domains.coding.statement import assemble

REPOSITORY: Final = "open-r1/codeforces"
SOURCE: Final = "codeforces"
LICENSE: Final = "CC BY 4.0"
PROBLEM_FILES: Final = "verifiable/train-*.parquet"
GENERATED_FILES: Final = "generated_tests/test_cases_*.parquet"
"""One file per contest, named by its number with at least four digits."""
NO_TESTS: Final = "the dataset holds none of its tests in full"

_STATED: Final = ("description", "input_format", "output_format")
"""The parts of a statement a problem must have in text, which some joke problems, stated in
images, lack."""
_CHOOSING: Final = (
    "id",
    "contest_id",
    "contest_start",
    "rating",
    "title",
    *_STATED,
    "input_mode",
    "interaction_format",
    "executable",
    "official_tests_complete",
    "generated_tests",
)
_STATING: Final = (
    "id",
    "time_limit",
    "memory_limit",
    "input_format",
    "output_format",
    "note",
    "examples",
    "official_tests",
    "generated_checker",
)


class DatasetFiles(Protocol):
    """The files of the dataset at its commit, by their paths in it."""

    def names(self, pattern: str) -> list[str]:
        """The paths that match the glob ``pattern``, sorted."""
        ...

    def open(self, name: str) -> AbstractContextManager[BinaryIO]: ...


class HubFiles:
    """The dataset's files on the Hub at ``revision``, read through ranged requests."""

    def __init__(self, revision: str) -> None:
        from huggingface_hub import HfFileSystem

        self._root = f"datasets/{REPOSITORY}@{revision}"
        self._files = HfFileSystem()

    def names(self, pattern: str) -> list[str]:
        found: list[str] = self._files.glob(f"{self._root}/{pattern}")  # pyright: ignore[reportUnknownMemberType]
        return sorted(name.removeprefix(f"{self._root}/") for name in found)

    def open(self, name: str) -> AbstractContextManager[BinaryIO]:
        return self._files.open(f"{self._root}/{name}", "rb")  # pyright: ignore[reportUnknownMemberType, reportReturnType]


@dataclass(frozen=True)
class Listed:
    """A problem the dataset holds that a training set may take, with where it is."""

    id: str
    contest: str
    started: date
    difficulty: str
    title: str
    description: str
    official_complete: bool
    """The dataset holds every official test in full."""
    file: str
    row_group: int
    source: str = SOURCE


def listed(files: DatasetFiles) -> Iterator[Listed]:
    """The dataset's problems that are stated in text, read standard input, are not interactive,
    have a rating and are judged on tests: official ones it holds in full, or generated ones."""
    for name in files.names(PROBLEM_FILES):
        with files.open(name) as file:
            parquet = pq.ParquetFile(file)
            groups = cast(int, parquet.num_row_groups)  # pyright: ignore[reportUnknownMemberType]
            for group in range(groups):
                rows = _rows(parquet, _CHOOSING, group)
                yield from (_listed(row, name, group) for row in rows if _takes(row))


def problems(
    files: DatasetFiles, chosen: Sequence[Listed], time_factor: float
) -> Iterator[tuple[Problem, list[Test]] | Exclusion]:
    """The ``chosen`` problems, in that order, each with its tests, the official ones when the
    dataset holds them in full and then the generated ones, or why it is left out: its samples
    cannot be read, or it has no tests."""
    groups: dict[tuple[str, int], list[Listed]] = {}
    for problem in chosen:
        groups.setdefault((problem.file, problem.row_group), []).append(problem)
    stated: dict[str, dict[str, Any]] = {}
    for (name, group), wanted in groups.items():
        ids = {problem.id for problem in wanted}
        with files.open(name) as file:
            rows = _rows(pq.ParquetFile(file), _STATING, group)
        stated.update((key, row) for row in rows if (key := problem_id(row["id"])) in ids)
    generated = _generated_tests(files, chosen)
    for problem in chosen:
        try:
            read = _problem(problem, stated[problem.id], generated.get(problem.id, []), time_factor)
        except FormatError as error:
            yield Exclusion(id=problem.id, reason=f"its samples cannot be read: {error}")
            continue
        yield read if read[1] else Exclusion(id=problem.id, reason=NO_TESTS)


def problem_id(dataset_id: str) -> str:
    """The set's id of the problem the dataset calls ``dataset_id``, such as ``1234/B1``: the
    id the eval set gives the same Codeforces problem."""
    contest, index = dataset_id.split("/")
    return f"{SOURCE}-{contest}-{index}".lower()


def _rows(
    parquet: pq.ParquetFile, columns: Sequence[str], group: int | None = None
) -> list[dict[str, Any]]:
    """The rows of ``columns`` in ``parquet``, or in its row group ``group``."""
    table = cast(
        Any,
        parquet.read(columns=list(columns))  # pyright: ignore[reportUnknownMemberType]
        if group is None
        else parquet.read_row_group(group, columns=list(columns)),  # pyright: ignore[reportUnknownMemberType]
    )
    return cast(list[dict[str, Any]], table.to_pylist())


def _takes(row: Mapping[str, Any]) -> bool:
    return (
        all(row[field] for field in _STATED)
        and bool(row["executable"])
        and row["input_mode"] == "stdio"
        and not row["interaction_format"]
        and row["rating"] is not None
        and (bool(row["official_tests_complete"]) or bool(row["generated_tests"]))
    )


def _listed(row: Mapping[str, Any], file: str, group: int) -> Listed:
    return Listed(
        id=problem_id(row["id"]),
        contest=str(row["contest_id"]),
        started=datetime.fromtimestamp(row["contest_start"], UTC).date(),
        difficulty=difficulty(row["rating"], DIFFICULTIES),
        title=row["title"],
        description=row["description"],
        official_complete=bool(row["official_tests_complete"]),
        file=file,
        row_group=group,
    )


def _generated_tests(files: DatasetFiles, chosen: Sequence[Listed]) -> dict[str, list[Test]]:
    by_contest: dict[str, set[str]] = {}
    for problem in chosen:
        by_contest.setdefault(problem.contest, set()).add(problem.id)
    published = set(files.names(GENERATED_FILES))
    tests: dict[str, list[Test]] = {}
    for contest, ids in sorted(by_contest.items()):
        name = GENERATED_FILES.replace("*", f"{int(contest):04d}")
        if name not in published:
            continue
        with files.open(name) as file:
            rows = _rows(pq.ParquetFile(file), ("problem_id", "test_i", "input", "output"))
        for row in sorted(rows, key=lambda row: row["test_i"]):
            owner = problem_id(row["problem_id"])
            if owner in ids:
                tests.setdefault(owner, []).append(
                    Test(
                        name=f"generated/{row['test_i']}", input=row["input"], answer=row["output"]
                    )
                )
    return tests


def _problem(
    listed: Listed, row: Mapping[str, Any], generated: list[Test], time_factor: float
) -> tuple[Problem, list[Test]]:
    examples: list[dict[str, str]] = row["examples"] or []
    samples = sample_tests([e["input"] for e in examples], [e["output"] for e in examples])
    sections = [
        listed.description,
        f"## Input\n\n{row['input_format']}",
        f"## Output\n\n{row['output_format']}",
        *([f"## Note\n\n{row['note']}"] if row["note"] else []),
    ]
    official = [
        Test(name=f"official/{number}", input=test["input"], answer=test["output"])
        for number, test in enumerate(row["official_tests"] or [], start=1)
    ]
    checker = row["generated_checker"]
    problem = Problem(
        id=listed.id,
        source=SOURCE,
        contest=listed.contest,
        name=listed.title,
        date=listed.started,
        difficulty=listed.difficulty,
        statement=assemble(listed.title, "\n\n".join(sections), samples),
        figure=False,
        tests=TestKind.GENERATED if generated else TestKind.OFFICIAL,
        judge=CheckerJudge(source=checker) if checker else DefaultJudge(),
        memory_bytes=int(row["memory_limit"] * 2**20),
        license=LICENSE,
        credits=f"Codeforces problem {listed.id}, from the {REPOSITORY} dataset",
        time_seconds=row["time_limit"] * time_factor,
        reference_checked=False,
    )
    return problem, [*(official if listed.official_complete else []), *generated]
