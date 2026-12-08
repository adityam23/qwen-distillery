"""Stand-ins for the coding domain's tests: tiny ICPC packages in both versions of the format,
contest archives served over a fake transport, and sample records.

Every problem is the same: print the sum of two integers.
"""

import io
import tempfile
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Final

import httpx
import yaml

from distillery.domains.coding.layout import SetFiles, Subsets
from distillery.domains.coding.records import (
    Candidate,
    DefaultJudge,
    Judge,
    Problem,
    ProblemBase,
    Test,
    TestKind,
    ValidatorJudge,
)

SOLUTION: Final = "a, b = map(int, input().split())\nprint(a + b)\n"
SLOW_SOLUTION: Final = "import time\ntime.sleep(3)\n" + SOLUTION
WRONG_SOLUTION: Final = "a, b = map(int, input().split())\nprint(a - b)\n"

SAMPLE: Final = Test(name="sample/1", input="1 2\n", answer="3\n")
TESTS: Final = (SAMPLE, Test(name="secret/1", input="5 7\n", answer="12\n"))

VALIDATOR: Final = """#include <fstream>
#include <iostream>
int main(int argc, char** argv) {
    std::ifstream answer(argv[2]);
    long long expected, given;
    answer >> expected;
    if (!(std::cin >> given) || given != expected) {
        std::ofstream(std::string(argv[3]) + "/judgemessage.txt") << "expected " << expected;
        return 43;
    }
    return 42;
}
"""
"""An output validator that accepts the answer's integer and nothing else."""

FIGURE: Final = r"""
\begin{figure}
\centering
\includegraphics{numbers.png}
\caption{Two numbers being added.}
\end{figure}
"""

CONTEST_DATE: Final = date(2026, 4, 25)


@dataclass(frozen=True)
class Package:
    """A problem package to write: ``legacy`` picks the version of the format."""

    name: str = "addition"
    legacy: bool = False
    validator: bool = False
    interactive: bool = False
    figure: bool = False
    time_limit: float | None = 1.0
    """Stated in ``problem.yaml``, in the 2025-09 format only."""
    references: tuple[str, ...] = (SOLUTION,)
    tests: tuple[Test, ...] = TESTS
    extra: Mapping[str, Any] = field(default_factory=dict[str, Any])
    """More ``problem.yaml`` keys."""

    def write(self, directory: Path) -> Path:
        """Write the package to ``directory``; returns ``directory``."""
        config: dict[str, Any] = {
            "name": {"en": "Addition"},
            "license": "cc by-sa",
            "credits": {"authors": ["Ada", "Alan"]},
        }
        if self.legacy:
            validation = "custom" if self.validator else "default"
            config["validation"] = f"{validation} interactive" if self.interactive else validation
            config["limits"] = {"time_multiplier": 2.0}
        else:
            config["problem_format_version"] = "2025-09"
            config["type"] = "interactive" if self.interactive else "pass-fail"
            config["limits"] = {} if self.time_limit is None else {"time_limit": self.time_limit}
        config.update(self.extra)
        _write(directory / "problem.yaml", _yaml(config))
        statement = "problem_statement" if self.legacy else "statement"
        _write(directory / statement / "problem.en.tex", self._statement())
        for test in self.tests:
            _write(directory / "data" / f"{test.name}.in", test.input)
            _write(directory / "data" / f"{test.name}.ans", test.answer)
        if self.validator:
            validators = "output_validators/sum" if self.legacy else "output_validator"
            _write(directory / validators / "validate.cpp", VALIDATOR)
        for number, reference in enumerate(self.references):
            _write(directory / "submissions" / "accepted" / f"ref{number}.py", reference)
        return directory

    def _statement(self) -> str:
        figure = FIGURE if self.figure else ""
        return (
            "\\problemname{}\n\\illustration{0.3}{numbers.png}{Numbers}\n"
            f"Add two integers.\n{figure}\n"
            "\\begin{Input}\nOne line with two integers $a$ and $b$.\n\\end{Input}\n"
            "\\begin{Output}\nOutput $a+b$.\n\\end{Output}\n"
        )


def contest_archive(
    packages: Sequence[Package], start: date = CONTEST_DATE, time_limits: bool = True
) -> bytes:
    """A contest archive zip as the Delft contests publish it: a zip per problem, with the
    contest's ``problems.yaml`` and ``contest.yaml``."""
    listed = [{"id": p.name, **({"time_limit": 2.0} if time_limits else {})} for p in packages]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("problems.yaml", _yaml(listed))
        archive.writestr("contest.yaml", _yaml({"start_time": f"{start}T13:00:00+02:00"}))
        archive.writestr("samples.zip", _zip({}))
        for package in packages:
            archive.writestr(f"{package.name}.zip", _zip(_package_files(package)))
    return buffer.getvalue()


def archive_client(archives: Mapping[str, bytes], robots: str | None = None) -> httpx.Client:
    """A client that serves each archive at its URL, and ``robots`` or nothing at
    ``/robots.txt``."""

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404) if robots is None else httpx.Response(200, text=robots)
        archive = archives.get(str(request.url))
        return httpx.Response(404) if archive is None else httpx.Response(200, content=archive)

    return httpx.Client(transport=httpx.MockTransport(handle))


def sample_problem(
    problem_id: str = "icpc-fpc2026-addition", judge: Judge | None = None, **changes: Any
) -> Problem:
    """A problem of the set, as ``filter`` writes it."""
    fields: dict[str, Any] = {
        "id": problem_id,
        "source": "icpc",
        "contest": "fpc2026",
        "name": "Addition",
        "date": CONTEST_DATE,
        "difficulty": "easy",
        "statement": "# Addition\n\nAdd two integers.\n",
        "figure": False,
        "tests": TestKind.OFFICIAL,
        "judge": judge or DefaultJudge(),
        "memory_bytes": 256 * 2**20,
        "license": "cc by-sa",
        "credits": "Ada, Alan",
        "time_seconds": 2.0,
        "reference_checked": True,
    }
    return Problem.model_validate({**fields, **changes})


FIXED: Final = ("icpc-fpc2026-addition", "icpc-fpc2026-sum")
"""The fixed subset of ``sample_set``."""


def sample_set(root: Path) -> SetFiles:
    """A published set in ``root``: the ``FIXED`` problems, one judged by its own validator,
    and one more outside the subsets, all with ``TESTS``."""
    problems = [
        sample_problem(FIXED[0]),
        sample_problem(FIXED[1], ValidatorJudge(sources={"validate.cpp": VALIDATOR}), name="Sum"),
        sample_problem("icpc-fpc2026-spare", difficulty="hard", figure=True),
    ]
    files = SetFiles(root)
    files.write_problems(problems)
    for problem in problems:
        files.write_tests(problem.id, TESTS)
    files.write_excluded([])
    files.write_subsets(Subsets(seed=1, fixed=FIXED, intermediate=FIXED[:1]))
    return files


def sample_candidate(
    problem_id: str = "icpc-fpc2026-addition",
    source_time_seconds: float | None = 1.0,
    **changes: Any,
) -> Candidate:
    """A problem as ``collect`` writes it."""
    problem = sample_problem(problem_id).model_dump(include=set(ProblemBase.model_fields))
    fields = {
        "source_time_seconds": source_time_seconds,
        "time_multiplier": 2.0,
        "references": (SOLUTION,),
    }
    return Candidate.model_validate({**problem, **fields, **changes})


def _yaml(data: Any) -> str:
    return yaml.safe_dump(data)  # pyright: ignore[reportUnknownMemberType]


def _package_files(package: Package) -> dict[str, bytes]:

    with tempfile.TemporaryDirectory() as scratch:
        root = package.write(Path(scratch, package.name))
        return {
            str(path.relative_to(root.parent)): path.read_bytes()
            for path in root.rglob("*")
            if path.is_file()
        }


def _zip(files: Mapping[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return buffer.getvalue()


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
