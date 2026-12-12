"""Conformance suite for ``SandboxPool`` (ADR-0015, ADR-0029, ADR-0041).

Subclass ``SandboxPoolContract`` and provide ``pool``, the pool under test. Tests of
isolation are skipped for a pool whose isolation is ``NONE``.
"""

import time

import pytest

from distillery.core.api.sandbox import ExecRequest, ExecResult, Isolation, SandboxPool
from distillery.core.testing.samples import EXEC_LIMITS, python_request


def _run_one(pool: SandboxPool, request: ExecRequest) -> ExecResult:
    [result] = pool.run([request])
    return result


def _isolated(pool: SandboxPool) -> None:
    if pool.capabilities.isolation is Isolation.NONE:
        pytest.skip("the pool isolates nothing")


class SandboxPoolContract:
    """Behaviour every SandboxPool must show."""

    def test_no_requests_give_no_results(self, pool: SandboxPool) -> None:
        assert list(pool.run([])) == []

    def test_a_clean_exit_and_its_output_are_reported(self, pool: SandboxPool) -> None:
        program = "import sys\nprint('out')\nprint('err', file=sys.stderr)"
        result = _run_one(pool, python_request("only", program))
        assert (result.id, result.exit_code, result.signal) == ("only", 0, None)
        assert (result.stdout, result.stderr) == (b"out\n", b"err\n")
        assert not result.timed_out
        assert not result.output_truncated

    def test_an_exit_status_is_reported(self, pool: SandboxPool) -> None:
        result = _run_one(pool, python_request("only", "raise SystemExit(3)"))
        assert (result.exit_code, result.signal) == (3, None)

    def test_a_killing_signal_is_reported(self, pool: SandboxPool) -> None:
        result = _run_one(
            pool, python_request("only", "import os, signal\nos.kill(os.getpid(), signal.SIGKILL)")
        )
        assert (result.exit_code, result.signal) == (None, 9)

    def test_stdin_and_files_are_given_to_the_program(self, pool: SandboxPool) -> None:
        program = "import sys\nprint(sys.stdin.read() + open('data/word').read())"
        files = {"input": b"hello ", "data/word": b"world"}
        result = _run_one(pool, python_request("only", program, files=files, stdin="input"))
        assert result.stdout == b"hello world\n"

    def test_the_wall_clock_limit_ends_a_program(self, pool: SandboxPool) -> None:
        limits = EXEC_LIMITS.model_copy(update={"wall_seconds": 0.5})
        started = time.monotonic()
        result = _run_one(
            pool, python_request("only", "import time\ntime.sleep(60)", limits=limits)
        )
        assert result.timed_out
        assert result.exit_code != 0
        assert time.monotonic() - started < 30

    def test_output_past_the_limit_is_dropped(self, pool: SandboxPool) -> None:
        limits = EXEC_LIMITS.model_copy(update={"output_bytes": 100})
        result = _run_one(pool, python_request("only", "print('x' * 10_000)", limits=limits))
        assert result.output_truncated
        assert result.stdout == b"x" * 100

    def test_output_is_held_to_the_output_limit_not_the_file_limit(self, pool: SandboxPool) -> None:
        limits = EXEC_LIMITS.model_copy(update={"output_bytes": 10_000, "file_bytes": 1_000})
        result = _run_one(pool, python_request("only", "print('x' * 5_000)", limits=limits))
        assert result.exit_code == 0
        assert result.stdout == b"x" * 5_000 + b"\n"

    def test_every_request_gets_one_result_naming_it(self, pool: SandboxPool) -> None:
        requests = [python_request(f"r{index}", f"print({index})") for index in range(8)]
        results = {result.id: result.stdout for result in pool.run(requests)}
        assert results == {f"r{index}": f"{index}\n".encode() for index in range(8)}

    def test_results_arrive_in_completion_order(self, pool: SandboxPool) -> None:
        if pool.capabilities.concurrency < 2:
            pytest.skip("the pool runs one execution at a time")
        requests = [
            python_request("slow", "import time\ntime.sleep(2)"),
            python_request("fast", "pass"),
        ]
        assert [result.id for result in pool.run(requests)] == ["fast", "slow"]

    def test_isolated_programs_cannot_open_sockets(self, pool: SandboxPool) -> None:
        _isolated(pool)
        program = "import socket\nsocket.socket(socket.AF_INET, socket.SOCK_DGRAM)"
        assert _run_one(pool, python_request("only", program)).exit_code != 0

    def test_isolated_programs_cannot_write_outside_their_directory(
        self, pool: SandboxPool
    ) -> None:
        _isolated(pool)
        program = "open('/tmp/distillery-sandbox-escape', 'w').write('x')"
        assert _run_one(pool, python_request("only", program)).exit_code != 0

    def test_the_cpu_limit_ends_an_isolated_program(self, pool: SandboxPool) -> None:
        _isolated(pool)
        limits = EXEC_LIMITS.model_copy(update={"cpu_seconds": 1})
        result = _run_one(pool, python_request("only", "while True:\n    pass", limits=limits))
        assert result.exit_code != 0
        assert not result.timed_out

    def test_an_isolated_stack_may_grow_to_the_memory_limit(self, pool: SandboxPool) -> None:
        _isolated(pool)
        program = "import resource\nprint(resource.getrlimit(resource.RLIMIT_STACK)[0])"
        result = _run_one(pool, python_request("only", program))
        assert int(result.stdout) == EXEC_LIMITS.memory_bytes

    def test_the_file_limit_ends_an_isolated_program(self, pool: SandboxPool) -> None:
        _isolated(pool)
        limits = EXEC_LIMITS.model_copy(update={"output_bytes": 1_000, "file_bytes": 1_000})
        program = "with open('big', 'w') as big:\n    big.write('x' * 5_000)"
        assert _run_one(pool, python_request("only", program, limits=limits)).exit_code != 0

    def test_the_memory_limit_ends_an_isolated_program(self, pool: SandboxPool) -> None:
        _isolated(pool)
        limits = EXEC_LIMITS.model_copy(update={"memory_bytes": 256 * 2**20})
        result = _run_one(
            pool, python_request("only", "blob = bytearray(1024 * 2**20)", limits=limits)
        )
        assert result.exit_code != 0
