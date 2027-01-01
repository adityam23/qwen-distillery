"""Running programs and judging their outputs in a sandbox (ADR-0042, ADR-0049, ADR-0055,
ADR-0057).

Programs are Python or C++; C++ is compiled in the sandbox once per source. Each run of a
program is one execution. A solution of a function-call problem is judged as the program the
harness makes of it. Judging runs each program's tests in rounds over every program being
judged, so the sandbox stays busy, and a program stops at its first failing test. Outputs are
checked outside the sandbox by the ICPC default validator, or inside it by the problem's own
validator, compiled there once per problem, or by its Python checker.
"""

import hashlib
import math
import re
import shlex
import signal
import sys
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from typing import Final

from distillery.core.api import ExecLimits, ExecRequest, ExecResult, SandboxPool
from distillery.domains.coding.harness import runnable
from distillery.domains.coding.records import (
    CheckerJudge,
    DefaultJudge,
    Judge,
    Language,
    ProblemBase,
    Program,
    Test,
    ValidatorJudge,
)

PYTHON: Final = str(Path(sys.base_prefix, "bin", "python3"))
"""The interpreter programs run with: the base installation, outside any virtual environment."""

VALIDATOR_ACCEPTS: Final = 42
VALIDATOR_REJECTS: Final = 43
CHECKER_ACCEPTS: Final = frozenset({"1", "100"})
"""What a Python checker prints for a right output, a full score out of 1 or out of 100."""

COMPILE_LIMITS: Final = ExecLimits(
    cpu_seconds=120,
    wall_seconds=180,
    memory_bytes=4 * 2**30,
    processes=16,
    output_bytes=64 * 2**20,
    file_bytes=64 * 2**20,
)
"""Room for g++ to build a program, whose binary comes back as standard output."""

VALIDATE_LIMITS: Final = ExecLimits(
    cpu_seconds=60,
    wall_seconds=120,
    memory_bytes=4 * 2**30,
    processes=4,
    output_bytes=2**20,
    file_bytes=16 * 2**20,
)

MIN_OUTPUT_BYTES: Final = 2**20
"""The least standard output a run may write."""

_SLACK_SECONDS: Final = 0.5
"""How long past its limit a program may run before it is killed. It fails either way."""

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
    program: Program


@dataclass(frozen=True)
class Outcome:
    passed: bool
    detail: str
    seconds: float
    """The longest a test it ran took, in wall-clock seconds."""


@dataclass(frozen=True)
class Run:
    """One run of a program: ``key`` is unique among the runs made together."""

    key: str
    program: Program
    limits: Limits
    input: str | None
    """Its standard input, or ``None`` for none."""
    arguments: tuple[str, ...] = ()
    output_bytes: int = MIN_OUTPUT_BYTES


@dataclass(frozen=True)
class Ran:
    """How a run went: ``failure`` is ``None`` when it exited 0 within its limits."""

    output: bytes
    failure: str | None
    seconds: float


@dataclass(frozen=True)
class Check:
    """An output to check against a test of a problem by the problem's judge."""

    key: str
    problem_id: str
    test: Test
    output: bytes


@dataclass
class _Progress:
    submission: Submission
    test: int = 0
    seconds: float = 0.0
    failure: str | None = None


class Judging:
    """Runs and judges programs in ``sandbox``, compiling each C++ source and each problem's
    validator once."""

    def __init__(self, sandbox: SandboxPool) -> None:
        self._sandbox = sandbox
        self._validators: dict[str, bytes | str] = {}
        """Each problem's compiled validator, or why it did not compile."""
        self._binaries: dict[str, bytes | str] = {}
        """Each C++ program's binary by the digest of its source, or why it did not compile."""

    def judge(
        self,
        submissions: Sequence[Submission],
        problems: Mapping[str, ProblemBase],
        limits: Callable[[Submission], Limits],
        tests: Callable[[str], Sequence[Test]],
    ) -> Iterator[tuple[Submission, Outcome]]:
        """Judge ``submissions`` by the judges and ``tests`` of their ``problems``, each under
        its ``limits``, and yield each one's outcome as it is known.

        Problems are judged a few at a time, so only their tests are held at once."""
        by_problem: dict[str, list[Submission]] = {}
        for submission in submissions:
            by_problem.setdefault(submission.problem_id, []).append(submission)
        concurrency = self._sandbox.capabilities.concurrency
        per_problem = max(1, math.ceil(len(submissions) / max(1, len(by_problem))))
        chunk = max(1, math.ceil(2 * concurrency / per_problem))
        judges = {problem: problems[problem].judge for problem in by_problem}
        for chosen_problems in batched(by_problem, chunk):
            self.compile_validators({problem: judges[problem] for problem in chosen_problems})
            held = {problem: tests(problem) for problem in chosen_problems}
            chosen = {
                s.id: (s, runnable(problems[problem].call, s.program))
                for problem in chosen_problems
                for s in by_problem[problem]
            }
            yield from self._rounds(chosen, judges, limits, held)

    def compile_validators(self, judges: Mapping[str, Judge]) -> dict[str, str]:
        """Compile the validators of the problems ``judges`` names that have one and are not
        compiled yet. Returns why each that does not compile does not, by problem."""
        self._validators.update(
            self._compile(
                {
                    problem: judge.sources
                    for problem, judge in judges.items()
                    if isinstance(judge, ValidatorJudge) and problem not in self._validators
                }
            )
        )
        return {
            problem: validator
            for problem in judges
            if isinstance(validator := self._validators.get(problem), str)
        }

    def run(self, runs: Sequence[Run]) -> dict[str, Ran]:
        """How each of ``runs`` went, by key. A C++ program that does not compile fails."""
        self._compile_programs(run.program for run in runs)
        ran: dict[str, Ran] = {}
        requests: list[ExecRequest] = []
        by_key = {run.key: run for run in runs}
        for run in runs:
            binary = self._binary(run.program)
            if isinstance(binary, str):
                ran[run.key] = Ran(b"", f"does not compile: {binary}", 0.0)
            else:
                requests.append(_run_request(run, binary))
        for result in self._sandbox.run(requests):
            ran[result.id] = _ran(result, by_key[result.id].limits.time_seconds)
        return ran

    def check(self, checks: Sequence[Check], judges: Mapping[str, Judge]) -> dict[str, str | None]:
        """Why each output of ``checks`` is wrong by its problem's judge, or ``None`` when it
        is right, by key, in the order of ``checks``."""
        broken = self.compile_validators(
            {check.problem_id: judges[check.problem_id] for check in checks}
        )
        verdicts: dict[str, str | None] = {}
        requests: list[ExecRequest] = []
        for check in checks:
            judge = judges[check.problem_id]
            if isinstance(judge, DefaultJudge):
                verdicts[check.key] = compare(
                    judge, check.output.decode(errors="replace"), check.test.answer
                )
            elif isinstance(judge, CheckerJudge):
                requests.append(_checker_request(check, judge))
            elif check.problem_id in broken:
                verdicts[check.key] = f"validator does not compile: {broken[check.problem_id]}"
            else:
                binary = self._validators[check.problem_id]
                assert isinstance(binary, bytes)
                requests.append(_validate_request(check, binary, judge))
        by_key = {check.key: judges[check.problem_id] for check in checks}
        for result in self._sandbox.run(requests):
            if isinstance(by_key[result.id], CheckerJudge):
                verdicts[result.id] = _checker_verdict(result)
            else:
                verdicts[result.id] = _validator_verdict(result)
        return {check.key: verdicts[check.key] for check in checks}

    def _rounds(
        self,
        submissions: Mapping[str, tuple[Submission, Program]],
        judges: Mapping[str, Judge],
        limits: Callable[[Submission], Limits],
        tests: Mapping[str, Sequence[Test]],
    ) -> Iterator[tuple[Submission, Outcome]]:
        """Judge each submission by running the program it is paired with, by its id."""
        running: dict[str, _Progress] = {}
        for submission, _ in submissions.values():
            validator = self._validators.get(submission.problem_id)
            if isinstance(validator, str):
                yield submission, Outcome(False, f"validator does not compile: {validator}", 0)
            else:
                running[submission.id] = _Progress(submission)
        while running:
            for progress in [p for p in running.values() if p.test == len(_tests(p, tests))]:
                del running[progress.submission.id]
                yield progress.submission, Outcome(True, "passed", progress.seconds)
            current = {key: _tests(p, tests)[p.test] for key, p in running.items()}
            ran = self.run(
                [
                    Run(
                        key=key,
                        program=submissions[key][1],
                        limits=limits(progress.submission),
                        input=current[key].input,
                        output_bytes=max(MIN_OUTPUT_BYTES, 2 * len(current[key].answer.encode())),
                    )
                    for key, progress in running.items()
                ]
            )
            checks: list[Check] = []
            for key, result in ran.items():
                progress = running[key]
                progress.seconds = max(progress.seconds, result.seconds)
                progress.failure = result.failure
                if result.failure is None:
                    problem = progress.submission.problem_id
                    checks.append(Check(key, problem, current[key], result.output))
            for key, verdict in self.check(checks, judges).items():
                running[key].failure = verdict
            for key in [key for key, p in running.items() if p.failure is not None]:
                progress = running.pop(key)
                detail = f"test {progress.test + 1}: {progress.failure}"
                yield progress.submission, Outcome(False, detail, progress.seconds)
            for progress in running.values():
                progress.test += 1

    def _compile_programs(self, programs: Iterable[Program]) -> None:
        sources = {
            _digest(program.source): {"main.cpp": program.source}
            for program in programs
            if program.language is Language.CPP and _digest(program.source) not in self._binaries
        }
        self._binaries.update(self._compile(sources))

    def _binary(self, program: Program) -> bytes | str | None:
        """The program's binary, why it did not compile, or ``None`` for a Python program."""
        if program.language is Language.PYTHON:
            return None
        return self._binaries[_digest(program.source)]

    def _compile(self, sources: Mapping[str, Mapping[str, str]]) -> dict[str, bytes | str]:
        """Compile each set of C++ ``sources``: its binary, or why it did not compile."""
        compiled: dict[str, bytes | str] = {}
        requests = [_compile_request(key, files) for key, files in sources.items()]
        for result in self._sandbox.run(requests):
            if result.exit_code == 0 and not result.output_truncated:
                compiled[result.id] = result.stdout
            else:
                compiled[result.id] = _tail(result.stderr) or _ending(result)
        return compiled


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


def _digest(source: str) -> str:
    return hashlib.sha256(source.encode()).hexdigest()


def _run_request(run: Run, binary: bytes | None) -> ExecRequest:
    files: dict[str, bytes | Path] = {}
    if binary is None:
        files["main.py"] = run.program.source.encode()
        command = (PYTHON, "-I", "main.py", *run.arguments)
    else:
        files["main"] = binary
        command = ("sh", "-c", 'chmod +x main && exec ./main "$@"', "main", *run.arguments)
    if run.input is not None:
        files["input"] = run.input.encode()
    seconds = run.limits.time_seconds + _SLACK_SECONDS
    return ExecRequest(
        id=run.key,
        command=command,
        files=files,
        stdin=None if run.input is None else "input",
        limits=ExecLimits(
            cpu_seconds=seconds,
            wall_seconds=seconds,
            memory_bytes=run.limits.memory_bytes,
            processes=4,
            output_bytes=run.output_bytes,
            file_bytes=MIN_OUTPUT_BYTES,
        ),
    )


def _ran(result: ExecResult, time_seconds: float) -> Ran:
    if result.timed_out or result.signal == signal.SIGXCPU:
        failure = "time limit exceeded"
    elif result.wall_seconds > time_seconds:
        failure = f"time limit exceeded ({result.wall_seconds:.2f} s)"
    elif result.exit_code != 0:
        failure = f"runtime error ({_ending(result)}): {_tail(result.stderr)}"
    elif result.output_truncated:
        failure = "output limit exceeded"
    else:
        failure = None
    return Ran(result.stdout, failure, result.wall_seconds)


def _compile_request(key: str, sources: Mapping[str, str]) -> ExecRequest:
    names = sorted(name for name in sources if name.endswith(_CPP))
    build = shlex.join(["g++", "-std=gnu++20", "-O2", "-o", "../binary", *names])
    return ExecRequest(
        id=key,
        command=("sh", "-c", f"cd source && {build} >&2 && cat ../binary"),
        files={f"source/{name}": text.encode() for name, text in sources.items()},
        limits=COMPILE_LIMITS,
    )


def _validate_request(check: Check, binary: bytes, judge: ValidatorJudge) -> ExecRequest:
    validate = shlex.join(["./validator", "input", "answer", "feedback", *judge.arguments])
    return ExecRequest(
        id=check.key,
        command=(
            "sh",
            "-c",
            f"chmod +x validator && mkdir feedback && {validate} < output; status=$?; "
            "cat feedback/judgemessage.txt 2>/dev/null; exit $status",
        ),
        files={
            "validator": binary,
            "input": check.test.input.encode(),
            "answer": check.test.answer.encode(),
            "output": check.output,
        },
        limits=VALIDATE_LIMITS,
    )


def _validator_verdict(result: ExecResult) -> str | None:
    if result.exit_code == VALIDATOR_ACCEPTS:
        return None
    if result.exit_code == VALIDATOR_REJECTS:
        return f"wrong answer: {_tail(result.stdout)}"
    return f"validator failed ({_ending(result)})"


def _checker_request(check: Check, judge: CheckerJudge) -> ExecRequest:
    return ExecRequest(
        id=check.key,
        command=(PYTHON, "-I", "checker.py", "input", "answer", "output"),
        files={
            "checker.py": judge.source.encode(),
            "input": check.test.input.encode(),
            "answer": check.test.answer.encode(),
            "output": check.output,
        },
        limits=VALIDATE_LIMITS,
    )


def _checker_verdict(result: ExecResult) -> str | None:
    printed = "".join(result.stdout.decode(errors="replace").split())
    if printed in CHECKER_ACCEPTS:
        return None
    if result.exit_code != 0 or result.timed_out:
        return f"checker failed ({_ending(result)}): {_tail(result.stderr)}"
    return f"wrong answer: the checker printed {printed[:40]!r}"


def _ending(result: ExecResult) -> str:
    if result.timed_out:
        return "timed out"
    if result.signal is not None:
        return f"signal {result.signal}"
    return f"exit {result.exit_code}"


def _tail(output: bytes, length: int = 200) -> str:
    return output.decode(errors="replace").strip()[-length:]
