"""Reading ICPC problem packages (ADR-0042, ADR-0049).

Two versions of the format are read: 2025-09 (``type``, ``statement/``, ``output_validator/``),
which the Delft contests publish, and the legacy one (``validation``, ``problem_statement/``,
``output_validators/<name>/``), which ``mzuenni/kattis-export`` holds GCPC in. Each package
becomes a ``Candidate`` with its tests, or an ``Exclusion`` saying why it cannot.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Final

from distillery.core.api import files_under
from distillery.domains.coding.files import (
    FormatError,
    as_list,
    as_mapping,
    as_number,
    read_text,
    read_yaml,
)
from distillery.domains.coding.records import (
    Candidate,
    Collected,
    DefaultJudge,
    Exclusion,
    Judge,
    Program,
    Test,
    TestKind,
    ValidatorJudge,
    python,
)
from distillery.domains.coding.statement import to_markdown

SOURCE: Final = "icpc"

DEFAULT_MEMORY_MIB: Final = 2048
"""The memory limit of a package that states none, in both versions of the format."""

DEFAULT_TIME_MULTIPLIER: Final = {"2025-09": 2.0, "legacy": 5.0}
"""How far the slowest accepted solution may be from a time limit the package derives."""

_STATEMENTS: Final = ("statement/problem.en.tex", "problem_statement/problem.en.tex")
_CPP: Final = (".cpp", ".cc", ".cxx")
_VALIDATOR_SOURCES: Final = (*_CPP, ".h", ".hpp")
_FLAG_FILES: Final = ("test_group.yaml", "testdata.yaml")


@dataclass(frozen=True)
class Contest:
    """What a package's own files do not say about the contest it comes from."""

    name: str
    date: date
    difficulty: str
    time_limits: Mapping[str, float]
    """Time limits by problem, from the contest's ``problems.yaml``."""


def read_package(directory: Path, name: str, contest: Contest) -> Collected:
    """The problem ``name`` of ``contest``, whose package is in ``directory``, with its tests.
    ``name`` is the problem's short name in the contest, such as ``animalattire``."""
    problem_id = problem_id_of(contest, name)
    try:
        return _read(directory, name, contest, problem_id)
    except FormatError as error:
        return Exclusion(id=problem_id, reason=str(error))


def problem_id_of(contest: Contest, name: str) -> str:
    return f"{SOURCE}-{contest.name}-{name}".lower()


def _read(
    directory: Path, short_name: str, contest: Contest, problem_id: str
) -> tuple[Candidate, list[Test]]:
    config = as_mapping(read_yaml(directory / "problem.yaml"))
    legacy = "problem_format_version" not in config
    _refuse_interaction(config, legacy=legacy)
    limits = as_mapping(config.get("limits", {}))
    samples = _tests(directory / "data" / "sample")
    tests = [*samples, *_tests(directory / "data" / "secret")]
    if not tests:
        raise FormatError("no tests")
    name = _name(config, short_name)
    statement = to_markdown(_statement(directory), title=name, samples=samples)
    candidate = Candidate(
        id=problem_id,
        source=SOURCE,
        contest=contest.name,
        name=name,
        date=contest.date,
        difficulty=contest.difficulty,
        statement=statement.markdown,
        figure=statement.figure,
        tests=TestKind.OFFICIAL,
        judge=_judge(directory, config, legacy=legacy),
        memory_bytes=int(as_number(limits.get("memory", DEFAULT_MEMORY_MIB))) * 2**20,
        license=str(config.get("license", "unknown")),
        credits=_credits(config),
        source_time_seconds=_time_limit(limits, contest.time_limits.get(short_name)),
        time_multiplier=_time_multiplier(limits, legacy=legacy),
        references=_references(directory),
    )
    return candidate, tests


def _refuse_interaction(config: Mapping[str, Any], *, legacy: bool) -> None:
    kind = str(config.get("validation" if legacy else "type", "default"))
    for unsupported in ("interactive", "multi-pass"):
        if unsupported in kind.split():
            raise FormatError(f"{unsupported} problem")


def _tests(directory: Path) -> list[Test]:
    tests: list[Test] = []
    for given in sorted(directory.rglob("*.in")):
        answer = given.with_suffix(".ans")
        if not answer.is_file():
            raise FormatError(f"test {given.relative_to(directory.parent)} has no answer")
        tests.append(
            Test(
                name=str(given.relative_to(directory.parent).with_suffix("")),
                input=read_text(given),
                answer=read_text(answer),
            )
        )
    return tests


def _statement(directory: Path) -> str:
    for name in _STATEMENTS:
        if (directory / name).is_file():
            return read_text(directory / name)
    raise FormatError("no English LaTeX statement")


def _judge(directory: Path, config: Mapping[str, Any], *, legacy: bool) -> Judge:
    arguments = _validator_arguments(directory, config)
    validators = _validator_directories(directory, config, legacy=legacy)
    if not validators:
        return _default_judge(arguments)
    if len(validators) > 1:
        raise FormatError("more than one output validator")
    files = files_under(validators[0])
    if not any(path.suffix in _CPP for path in files):
        raise FormatError("output validator is not C++")
    sources = {
        str(path.relative_to(validators[0])): read_text(path)
        for path in files
        if path.suffix in _VALIDATOR_SOURCES
    }
    return ValidatorJudge(sources=sources, arguments=tuple(arguments))


def _validator_directories(
    directory: Path, config: Mapping[str, Any], *, legacy: bool
) -> list[Path]:
    if not legacy:
        found = directory / "output_validator"
        return [found] if found.is_dir() else []
    if "custom" not in str(config.get("validation", "default")).split():
        return []
    parent = directory / "output_validators"
    found = sorted(path for path in parent.iterdir() if path.is_dir()) if parent.is_dir() else []
    if not found:
        raise FormatError("custom validation without an output validator")
    return found


def _validator_arguments(directory: Path, config: Mapping[str, Any]) -> list[str]:
    """The arguments every test's output is validated with. Arguments that differ between
    test groups are refused.

    A package built with BAPCtools may give them only in ``generators/generators.yaml``, whose
    ``test_group.yaml`` keys become the ``data/`` files when the tests are generated; the Delft
    archives ship the tests without those files."""
    data = directory / "data"
    groups = [
        (flags.parent, as_mapping(read_yaml(flags)))
        for flags in sorted(data.rglob("*.yaml"))
        if flags.name in _FLAG_FILES
    ]
    generators = directory / "generators" / "generators.yaml"
    if not groups and generators.is_file():
        groups = _generated_groups(as_mapping(read_yaml(generators)), data)
    arguments = str(config.get("validator_flags", "")).split()
    for group_directory, group in groups:
        given = group.get("output_validator_args", group.get("output_validator_flags"))
        if given is None:
            continue
        if group_directory != data:
            raise FormatError("output validator arguments differ between test groups")
        arguments += given.split() if isinstance(given, str) else [str(arg) for arg in given]
    return arguments


def _generated_groups(
    generators: Mapping[str, Any], directory: Path
) -> list[tuple[Path, Mapping[str, Any]]]:
    """The ``test_group.yaml`` settings ``generators`` gives the group in ``directory`` and each
    group in its ``data``, by the directory the group's tests are generated into."""
    groups: list[tuple[Path, Mapping[str, Any]]] = []
    if "test_group.yaml" in generators:
        groups.append((directory, as_mapping(generators["test_group.yaml"])))
    children = generators.get("data")
    if isinstance(children, Mapping):
        for name, child in as_mapping(children).items():
            if isinstance(child, Mapping):
                groups += _generated_groups(as_mapping(child), directory / str(name))
    return groups


def _default_judge(arguments: Sequence[str]) -> DefaultJudge:
    settings: dict[str, Any] = {}
    remaining = list(arguments)
    while remaining:
        flag = remaining.pop(0)
        if flag in {"case_sensitive", "space_change_sensitive"}:
            settings[flag] = True
        elif flag in {"float_absolute_tolerance", "float_relative_tolerance", "float_tolerance"}:
            if not remaining:
                raise FormatError(f"{flag} without a value")
            value = as_number(remaining.pop(0))
            for name in ("float_absolute_tolerance", "float_relative_tolerance"):
                if flag in {name, "float_tolerance"}:
                    settings[name] = value
        else:
            raise FormatError(f"unknown default validator flag {flag!r}")
    return DefaultJudge.model_validate(settings)


def _time_limit(limits: Mapping[str, Any], contest_limit: float | None) -> float | None:
    stated = limits.get("time_limit", contest_limit)
    return None if stated is None else as_number(stated)


def _time_multiplier(limits: Mapping[str, Any], *, legacy: bool) -> float:
    if legacy:
        return as_number(limits.get("time_multiplier", DEFAULT_TIME_MULTIPLIER["legacy"]))
    multipliers = as_mapping(limits.get("time_multipliers", {}))
    return as_number(multipliers.get("ac_to_time_limit", DEFAULT_TIME_MULTIPLIER["2025-09"]))


def _references(directory: Path) -> tuple[Program, ...]:
    accepted = directory / "submissions" / "accepted"
    return tuple(python(read_text(path)) for path in sorted(accepted.glob("*.py")))


def _name(config: Mapping[str, Any], fallback: str) -> str:
    name = config.get("name", fallback)
    if isinstance(name, Mapping):
        return str(as_mapping(name).get("en", fallback))
    return str(name)


def _credits(config: Mapping[str, Any]) -> str:
    given = config.get("credits", config.get("author", ""))
    if not isinstance(given, Mapping):
        return str(given)
    authors = as_mapping(given).get("authors", [])
    if isinstance(authors, str):
        return authors
    return ", ".join(str(author) for author in as_list(authors))
