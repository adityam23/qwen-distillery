"""Judging Python programs against a problem's tests in a sandbox (ADR-0042, ADR-0049).

Each test of each program is one execution. Tests run in rounds over every program being
judged, so the sandbox stays busy, and a program stops at its first failing test. Outputs are
compared outside the sandbox by the ICPC default validator, or inside it by the problem's own
validator, compiled there once per problem.
"""

import math
import re
import shlex
import signal
import sys
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import Final

from distillery.core.api import ExecLimits, ExecRequest, ExecResult, SandboxPool
from distillery.domains.coding.records import DefaultJudge, Judge, Test, ValidatorJudge

PYTHON: Final = str(Path(sys.base_prefix, "bin", "python3"))
"""The interpreter programs run with: the base installation, outside any virtual environment."""

VALIDATOR_ACCEPTS: Final = 42
VALIDATOR_REJECTS: Final = 43

COMPILE_LIMITS: Final = ExecLimits(
    cpu_seconds=120,
    wall_seconds=180,
    memory_bytes=4 * 2**30,
    processes=16,
    output_bytes=64 * 2**20,
    file_bytes=64 * 2**20,
)
"""Room for g++ to build a validator, whose binary comes back as standard output."""

VALIDATE_LIMITS: Final = ExecLimits(
    cpu_seconds=60,
    wall_seconds=120,
    memory_bytes=4 * 2**30,
    processes=4,
    output_bytes=2**20,
    file_bytes=16 * 2**20,
)

_SLACK_SECONDS: Final = 0.5
"""How long past its limit a program may run before it is killed. It fails either way."""

_MIN_OUTPUT_BYTES: Final = 2**20
_CPP: Final = (".cpp", ".cc", ".cxx")


@dataclass(frozen=True)
class Limits:
    time_seconds: float
    memory_bytes: int


@dataclass(frozen=True)
class Submission:
    """A program to judge: ``id`` is unique among those judged together."""

    id: str
    problem_id: str
    program: str


@dataclass(frozen=True)
class Outcome:
    passed: bool
    detail: str
    seconds: float
    """The longest a test it ran took, in wall-clock seconds."""


@dataclass
class _Progress:
    submission: Submission
    test: int = 0
    seconds: float = 0.0
    failure: str | None = None


class Judging:
    """Judges programs in ``sandbox``, compiling each problem's validator once."""

    def __init__(self, sandbox: SandboxPool) -> None:
        self._sandbox = sandbox
        self._validators: dict[str, bytes | str] = {}
        """Each problem's compiled validator, or why it did not compile."""

    def judge(
        self,
        submissions: Sequence[Submission],
        judges: Mapping[str, Judge],
        limits: Callable[[Submission], Limits],
        tests: Callable[[str], Sequence[Test]],
    ) -> Iterator[tuple[Submission, Outcome]]:
        """Judge ``submissions`` by the ``judges`` and ``tests`` of their problems, each under
        its ``limits``, and yield each one's outcome as it is known.

        Problems are judged a few at a time, so only their tests are held at once."""
        by_problem: dict[str, list[Submission]] = {}
        for submission in submissions:
            by_problem.setdefault(submission.problem_id, []).append(submission)
        concurrency = self._sandbox.capabilities.concurrency
        per_problem = max(1, math.ceil(len(submissions) / max(1, len(by_problem))))
        chunk = max(1, math.ceil(2 * concurrency / per_problem))
        for problems in batched(by_problem, chunk):
            self.compile_validators({problem: judges[problem] for problem in problems})
            held = {problem: tests(problem) for problem in problems}
            chosen = [s for problem in problems for s in by_problem[problem]]
            yield from self._rounds(chosen, judges, limits, held)

    def compile_validators(self, judges: Mapping[str, Judge]) -> dict[str, str]:
        """Compile the validators of the problems ``judges`` names that have one and are not
        compiled yet. Returns why each that does not compile does not, by problem."""
        requests = [
            _compile_request(problem, judge)
            for problem, judge in judges.items()
            if isinstance(judge, ValidatorJudge) and problem not in self._validators
        ]
        for result in self._sandbox.run(requests):
            if result.exit_code == 0 and not result.output_truncated:
                self._validators[result.id] = result.stdout
            else:
                self._validators[result.id] = _tail(result.stderr) or _ending(result)
        return {
            problem: validator
            for problem in judges
            if isinstance(validator := self._validators.get(problem), str)
        }

    def _rounds(
        self,
        submissions: Sequence[Submission],
        judges: Mapping[str, Judge],
        limits: Callable[[Submission], Limits],
        tests: Mapping[str, Sequence[Test]],
    ) -> Iterator[tuple[Submission, Outcome]]:
        running: dict[str, _Progress] = {}
        for submission in submissions:
            validator = self._validators.get(submission.problem_id)
            if isinstance(validator, str):
                yield submission, Outcome(False, f"validator does not compile: {validator}", 0)
            else:
                running[submission.id] = _Progress(submission)
        while running:
            for progress in [p for p in running.values() if p.test == len(_tests(p, tests))]:
                del running[progress.submission.id]
                yield progress.submission, Outcome(True, "passed", progress.seconds)
            requests = {
                key: _answer_request(key, p, _tests(p, tests), limits(p.submission))
                for key, p in running.items()
            }
            outputs = self._run_answers(requests, running, limits)
            self._check(outputs, running, judges, tests)
            for key in [key for key, p in running.items() if p.failure is not None]:
                progress = running.pop(key)
                detail = f"test {progress.test + 1}: {progress.failure}"
                yield progress.submission, Outcome(False, detail, progress.seconds)
            for progress in running.values():
                progress.test += 1

    def _run_answers(
        self,
        requests: Mapping[str, ExecRequest],
        running: Mapping[str, _Progress],
        limits: Callable[[Submission], Limits],
    ) -> dict[str, bytes]:
        """Run one test of each program; the outputs of those that ran within their limits."""
        outputs: dict[str, bytes] = {}
        for result in self._sandbox.run(list(requests.values())):
            progress = running[result.id]
            progress.seconds = max(progress.seconds, result.wall_seconds)
            time_limit = limits(progress.submission).time_seconds
            if result.timed_out or result.signal == signal.SIGXCPU:
                progress.failure = "time limit exceeded"
            elif result.wall_seconds > time_limit:
                progress.failure = f"time limit exceeded ({result.wall_seconds:.2f} s)"
            elif result.exit_code != 0:
                progress.failure = f"runtime error ({_ending(result)}): {_tail(result.stderr)}"
            elif result.output_truncated:
                progress.failure = "output limit exceeded"
            else:
                outputs[result.id] = result.stdout
        return outputs

    def _check(
        self,
        outputs: Mapping[str, bytes],
        running: Mapping[str, _Progress],
        judges: Mapping[str, Judge],
        tests: Mapping[str, Sequence[Test]],
    ) -> None:
        validations: list[ExecRequest] = []
        for key, output in outputs.items():
            progress = running[key]
            test = _tests(progress, tests)[progress.test]
            judge = judges[progress.submission.problem_id]
            if isinstance(judge, DefaultJudge):
                progress.failure = compare(judge, output.decode(errors="replace"), test.answer)
            else:
                binary = self._validators[progress.submission.problem_id]
                assert isinstance(binary, bytes)
                validations.append(_validate_request(key, binary, judge, test, output))
        for result in self._sandbox.run(validations):
            if result.exit_code == VALIDATOR_REJECTS:
                running[result.id].failure = f"wrong answer: {_tail(result.stdout)}"
            elif result.exit_code != VALIDATOR_ACCEPTS:
                running[result.id].failure = f"validator failed ({_ending(result)})"


def compare(judge: DefaultJudge, output: str, answer: str) -> str | None:
    """Why ``output`` does not match ``answer`` by the ICPC default output validator, or
    ``None`` when it does."""
    split = _split_exact if judge.space_change_sensitive else str.split
    expected, given = split(answer), split(output)
    for index, (want, got) in enumerate(zip(expected, given, strict=False)):
        if not _token_matches(judge, want, got):
            return f"wrong answer: token {index + 1} is {got[:40]!r}, expected {want[:40]!r}"
    if len(given) != len(expected):
        return f"wrong answer: {len(given)} tokens, expected {len(expected)}"
    return None


def _split_exact(text: str) -> list[str]:
    return [part for part in re.split(r"(\s+)", text) if part]


def _token_matches(judge: DefaultJudge, want: str, got: str) -> bool:
    tolerant = (
        judge.float_absolute_tolerance is not None or judge.float_relative_tolerance is not None
    )
    if tolerant and (expected := _float(want)) is not None:
        value = _float(got)
        if value is None:
            return False
        error = abs(value - expected)
        return (
            judge.float_absolute_tolerance is not None and error <= judge.float_absolute_tolerance
        ) or (
            judge.float_relative_tolerance is not None
            and error <= judge.float_relative_tolerance * abs(expected)
        )
    if judge.case_sensitive:
        return want == got
    return want.casefold() == got.casefold()


def _float(token: str) -> float | None:
    try:
        value = float(token)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _tests(progress: _Progress, tests: Mapping[str, Sequence[Test]]) -> Sequence[Test]:
    return tests[progress.submission.problem_id]


def _answer_request(
    key: str, progress: _Progress, tests: Sequence[Test], limits: Limits
) -> ExecRequest:
    test = tests[progress.test]
    output_bytes = max(_MIN_OUTPUT_BYTES, 2 * len(test.answer.encode()))
    return ExecRequest(
        id=key,
        command=(PYTHON, "-I", "main.py"),
        files={"main.py": progress.submission.program.encode(), "input": test.input.encode()},
        stdin="input",
        limits=ExecLimits(
            cpu_seconds=limits.time_seconds + _SLACK_SECONDS,
            wall_seconds=limits.time_seconds + _SLACK_SECONDS,
            memory_bytes=limits.memory_bytes,
            processes=4,
            output_bytes=output_bytes,
            file_bytes=_MIN_OUTPUT_BYTES,
        ),
    )


def _compile_request(problem: str, judge: ValidatorJudge) -> ExecRequest:
    sources = sorted(name for name in judge.sources if name.endswith(_CPP))
    build = shlex.join(["g++", "-std=gnu++20", "-O2", "-o", "../validator", *sources])
    return ExecRequest(
        id=problem,
        command=("sh", "-c", f"cd source && {build} >&2 && cat ../validator"),
        files={f"source/{name}": text.encode() for name, text in judge.sources.items()},
        limits=COMPILE_LIMITS,
    )


def _validate_request(
    key: str, binary: bytes, judge: ValidatorJudge, test: Test, output: bytes
) -> ExecRequest:
    validate = shlex.join(["./validator", "input", "answer", "feedback", *judge.arguments])
    return ExecRequest(
        id=key,
        command=(
            "sh",
            "-c",
            f"chmod +x validator && mkdir feedback && {validate} < output; status=$?; "
            "cat feedback/judgemessage.txt 2>/dev/null; exit $status",
        ),
        files={
            "validator": binary,
            "input": test.input.encode(),
            "answer": test.answer.encode(),
            "output": output,
        },
        limits=VALIDATE_LIMITS,
    )


def _ending(result: ExecResult) -> str:
    if result.timed_out:
        return "timed out"
    if result.signal is not None:
        return f"signal {result.signal}"
    return f"exit {result.exit_code}"


def _tail(output: bytes, length: int = 200) -> str:
    return output.decode(errors="replace").strip()[-length:]
