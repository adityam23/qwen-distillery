from datetime import date
from pathlib import Path

import pytest

from distillery.domains.coding.icpc import Contest, read_package
from distillery.domains.coding.records import (
    Candidate,
    DefaultJudge,
    Exclusion,
    Test,
    ValidatorJudge,
    python,
)
from distillery.domains.coding.statement import FIGURE_MARKER
from distillery.domains.coding.testing import SOLUTION, TESTS, VALIDATOR, Package

CONTEST = Contest(name="fpc2026", date=date(2026, 4, 25), difficulty="easy", time_limits={})


def _read(tmp_path: Path, package: Package, contest: Contest = CONTEST) -> Candidate:
    read = read_package(package.write(tmp_path / package.name), package.name, contest)
    assert not isinstance(read, Exclusion), read
    return read[0]


def _excluded(tmp_path: Path, package: Package) -> str:
    read = read_package(package.write(tmp_path / package.name), package.name, CONTEST)
    assert isinstance(read, Exclusion)
    assert read.id == f"icpc-fpc2026-{package.name}"
    return read.reason


def test_reads_a_2025_09_package(tmp_path: Path) -> None:
    package = Package()
    read = read_package(package.write(tmp_path / "addition"), "addition", CONTEST)
    assert isinstance(read, tuple)
    candidate, tests = read
    assert tests == list(TESTS)
    assert candidate.id == "icpc-fpc2026-addition"
    assert (candidate.name, candidate.credits, candidate.license) == (
        "Addition",
        "Ada, Alan",
        "cc by-sa",
    )
    assert (candidate.date, candidate.difficulty) == (CONTEST.date, "easy")
    assert candidate.judge == DefaultJudge()
    assert candidate.source_time_seconds == 1.0
    assert candidate.time_multiplier == 2.0
    assert candidate.memory_bytes == 2048 * 2**20
    assert candidate.references == (python(SOLUTION),)
    assert not candidate.figure
    assert candidate.statement.startswith("# Addition\n")
    assert "## Sample 1" in candidate.statement


def test_reads_a_legacy_package_with_a_custom_validator(tmp_path: Path) -> None:
    candidate = _read(tmp_path, Package(legacy=True, validator=True))
    assert candidate.judge == ValidatorJudge(sources={"validate.cpp": VALIDATOR})
    assert candidate.source_time_seconds is None
    assert candidate.time_multiplier == 2.0


def test_a_contest_time_limit_applies_when_the_package_states_none(tmp_path: Path) -> None:
    contest = Contest(
        name="fpc2026", date=CONTEST.date, difficulty="easy", time_limits={"addition": 3.0}
    )
    candidate = _read(tmp_path, Package(time_limit=None), contest)
    assert candidate.source_time_seconds == 3.0


def test_marks_a_statement_with_a_figure(tmp_path: Path) -> None:
    candidate = _read(tmp_path, Package(figure=True))
    assert candidate.figure
    assert FIGURE_MARKER in candidate.statement
    assert "Two numbers being added." in candidate.statement


@pytest.mark.parametrize(
    ("validator_flags", "judge"),
    [
        (
            "case_sensitive space_change_sensitive",
            DefaultJudge(case_sensitive=True, space_change_sensitive=True),
        ),
        (
            "float_tolerance 1e-6",
            DefaultJudge(float_absolute_tolerance=1e-6, float_relative_tolerance=1e-6),
        ),
        ("float_relative_tolerance 0.1", DefaultJudge(float_relative_tolerance=0.1)),
    ],
)
def test_reads_default_validator_flags(
    tmp_path: Path, validator_flags: str, judge: DefaultJudge
) -> None:
    candidate = _read(tmp_path, Package(extra={"validator_flags": validator_flags}))
    assert candidate.judge == judge


def test_passes_data_level_flags_to_a_custom_validator(tmp_path: Path) -> None:
    directory = Package(validator=True).write(tmp_path / "addition")
    (directory / "data" / "testdata.yaml").write_text("output_validator_args: [strict, '2']\n")
    read = read_package(directory, "addition", CONTEST)
    assert isinstance(read, tuple)
    assert read[0].judge == ValidatorJudge(
        sources={"validate.cpp": VALIDATOR}, arguments=("strict", "2")
    )


@pytest.mark.parametrize(
    ("package", "reason"),
    [
        (Package(interactive=True), "interactive problem"),
        (Package(legacy=True, interactive=True), "interactive problem"),
        (Package(extra={"type": "multi-pass"}), "multi-pass problem"),
        (Package(tests=()), "no tests"),
        (Package(extra={"validator_flags": "lenient"}), "unknown default validator flag 'lenient'"),
        (Package(extra={"validator_flags": "float_tolerance"}), "float_tolerance without a value"),
        (Package(extra={"limits": "fast"}), "expected a mapping, got str"),
        (Package(extra={"limits": {"memory": "lots"}}), "expected a number, got 'lots'"),
    ],
)
def test_excludes_packages_it_cannot_judge(tmp_path: Path, package: Package, reason: str) -> None:
    assert _excluded(tmp_path, package) == reason


def test_excludes_a_test_without_an_answer(tmp_path: Path) -> None:
    directory = Package().write(tmp_path / "addition")
    (directory / "data" / "secret" / "1.ans").unlink()
    read = read_package(directory, "addition", CONTEST)
    assert isinstance(read, Exclusion)
    assert read.reason == "test secret/1.in has no answer"


GROUP_FLAGS = "output_validator_args: [float_tolerance, '1e-6']\n"


def _with_generators(tmp_path: Path, generators: str) -> Path:
    directory = Package().write(tmp_path / "addition")
    (directory / "generators").mkdir()
    (directory / "generators" / "generators.yaml").write_text(generators)
    return directory


def test_reads_flags_that_only_the_generators_give(tmp_path: Path) -> None:
    generators = f"solution: /submissions/a.py\ntest_group.yaml:\n  {GROUP_FLAGS}"
    read = read_package(_with_generators(tmp_path, generators), "addition", CONTEST)
    assert isinstance(read, tuple)
    assert read[0].judge == DefaultJudge(
        float_absolute_tolerance=1e-6, float_relative_tolerance=1e-6
    )


def test_prefers_the_flag_files_in_data_to_the_generators(tmp_path: Path) -> None:
    directory = _with_generators(tmp_path, f"test_group.yaml:\n  {GROUP_FLAGS}")
    (directory / "data" / "test_group.yaml").write_text("output_validator_args: case_sensitive\n")
    read = read_package(directory, "addition", CONTEST)
    assert isinstance(read, tuple)
    assert read[0].judge == DefaultJudge(case_sensitive=True)


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("data/secret/testdata.yaml", GROUP_FLAGS),
        (
            "generators/generators.yaml",
            f"data:\n  secret:\n    test_group.yaml:\n      {GROUP_FLAGS}",
        ),
    ],
)
def test_excludes_flags_that_differ_between_test_groups(
    tmp_path: Path, path: str, text: str
) -> None:
    directory = Package(validator=True).write(tmp_path / "addition")
    (directory / path).parent.mkdir(parents=True, exist_ok=True)
    (directory / path).write_text(text)
    read = read_package(directory, "addition", CONTEST)
    assert isinstance(read, Exclusion)
    assert read.reason == "output validator arguments differ between test groups"


def test_excludes_a_validator_that_is_not_cpp(tmp_path: Path) -> None:
    directory = Package().write(tmp_path / "addition")
    (directory / "output_validator").mkdir()
    (directory / "output_validator" / "validate.py").write_text("print()")
    read = read_package(directory, "addition", CONTEST)
    assert isinstance(read, Exclusion)
    assert read.reason == "output validator is not C++"


def test_excludes_custom_legacy_validation_without_a_validator(tmp_path: Path) -> None:
    directory = Package(legacy=True, validator=True).write(tmp_path / "addition")
    (directory / "output_validators" / "sum" / "validate.cpp").unlink()
    (directory / "output_validators" / "sum").rmdir()
    read = read_package(directory, "addition", CONTEST)
    assert isinstance(read, Exclusion)
    assert read.reason == "custom validation without an output validator"


@pytest.mark.parametrize(
    ("name", "file", "content", "reason"),
    [
        ("statement", "statement/problem.en.tex", None, "no English LaTeX statement"),
        ("yaml", "problem.yaml", "name: [", "problem.yaml is not valid YAML"),
        ("utf8", "data/sample/1.in", b"\xff", "1.in is not UTF-8"),
        ("pandoc", "statement/problem.en.tex", "\\illustration{x}", "statement does not convert"),
    ],
)
def test_excludes_unreadable_packages(
    tmp_path: Path, name: str, file: str, content: str | bytes | None, reason: str
) -> None:
    directory = Package(name=name).write(tmp_path / name)
    if content is None:
        (directory / file).unlink()
    elif isinstance(content, bytes):
        (directory / file).write_bytes(content)
    else:
        (directory / file).write_text(content)
    read = read_package(directory, name, CONTEST)
    assert isinstance(read, Exclusion)
    assert read.reason.startswith(reason)


def test_reads_tests_in_nested_groups_in_order(tmp_path: Path) -> None:
    tests = (
        Test(name="sample/1", input="1 1\n", answer="2\n"),
        *(
            Test(name=f"secret/group{group}/{number}", input="1 1\n", answer="2\n")
            for group in (2, 1)
            for number in (2, 1)
        ),
    )
    directory = Package(tests=tests).write(tmp_path / "addition")
    read = read_package(directory, "addition", CONTEST)
    assert isinstance(read, tuple)
    assert [test.name for test in read[1]] == [
        "sample/1",
        "secret/group1/1",
        "secret/group1/2",
        "secret/group2/1",
        "secret/group2/2",
    ]
