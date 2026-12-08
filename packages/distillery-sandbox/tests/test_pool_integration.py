"""The ``local`` pool's contract and escape tests, which need root to switch users.

As root they run directly; otherwise they run as root in a throwaway container.
"""

import os
from pathlib import Path

import pytest

from distillery.core.api import ExecLimits, PluginGroup, SandboxPool
from distillery.core.testing import EXEC_LIMITS, check_entry_point, python_request
from distillery.core.testing.contracts import SandboxPoolContract
from distillery.core.testing.services import run_in_container
from distillery.sandbox import LOCAL, LocalSandbox, LocalSandboxSettings
from distillery.sandbox.pool import FIRST_UID

pytestmark = pytest.mark.integration

AS_ROOT = os.geteuid() == 0
REPOSITORY = Path(__file__).resolve().parents[3]
IMAGE = "ghcr.io/astral-sh/uv:python3.12-bookworm-slim"
CONCURRENCY = 4

needs_root = pytest.mark.skipif(not AS_ROOT, reason="runs as root, in the container")


@pytest.fixture
def pool() -> SandboxPool:
    return LocalSandbox(LocalSandboxSettings(concurrency=CONCURRENCY))


STARTED = b"started"


def _fails(pool: SandboxPool, program: str, limits: ExecLimits = EXEC_LIMITS) -> bool:
    """Whether ``program`` started in the sandbox and then failed."""
    started = f"print({STARTED.decode()!r}, flush=True)\n"
    [result] = pool.run([python_request("escape", started + program, limits=limits)])
    return result.stdout.startswith(STARTED) and result.exit_code != 0


@needs_root
class TestLocalSandbox(SandboxPoolContract):
    def test_the_entry_point_builds_the_pool(self) -> None:
        check_entry_point(PluginGroup.SANDBOXES, "local", LOCAL, {"concurrency": 2})

    def test_programs_run_as_a_slot_user_and_may_write_their_directory(
        self, pool: SandboxPool
    ) -> None:
        program = "import os\nopen('out', 'w').write('x')\nprint(os.getuid(), open('out').read())"
        [result] = pool.run([python_request("user", program)])
        uid, written = result.stdout.split()
        assert FIRST_UID <= int(uid) < FIRST_UID + CONCURRENCY
        assert written == b"x"

    def test_programs_see_none_of_the_nodes_environment(self, pool: SandboxPool) -> None:
        os.environ["DISTILLERY_SECRET_PROBE"] = "x"
        [result] = pool.run([python_request("env", "import os\nprint(*sorted(os.environ))")])
        assert result.stdout.split() == [b"HOME", b"LANG", b"PATH", b"TMPDIR"]

    @pytest.mark.parametrize(
        "path", ["/proc/1/environ", "/etc/hostname", "/root", str(REPOSITORY / "pyproject.toml")]
    )
    def test_programs_cannot_read_outside_the_toolchain(self, pool: SandboxPool, path: str) -> None:
        assert _fails(pool, f"import os\nos.listdir({path!r}) if os.path.isdir({path!r}) "
                            f"else open({path!r}).read()")  # fmt: skip

    @pytest.mark.parametrize("family", ["AF_UNIX", "AF_INET6"])
    def test_programs_cannot_open_any_socket(self, pool: SandboxPool, family: str) -> None:
        assert _fails(pool, f"import socket\nsocket.socket(socket.{family})")

    @pytest.mark.parametrize(
        "program",
        [
            "import os\nos.setsid()",
            "import os\nos.setpgid(0, 0)",
            "import os, signal\nos.kill(1, signal.SIGKILL)",
            "import ctypes\nassert ctypes.CDLL(None).unshare(0x10000000) == 0",
        ],
        ids=["setsid", "setpgid", "signal", "unshare"],
    )
    def test_programs_cannot_leave_their_session_or_reach_other_processes(
        self, pool: SandboxPool, program: str
    ) -> None:
        assert _fails(pool, program)

    def test_programs_cannot_fork_past_the_process_limit(self, pool: SandboxPool) -> None:
        limits = EXEC_LIMITS.model_copy(update={"processes": 4})
        program = (
            "import os, time\n"
            "for _ in range(16):\n"
            "    if os.fork() == 0:\n"
            "        time.sleep(5)\n"
            "        os._exit(0)"
        )
        assert _fails(pool, program, limits)

    def test_processes_left_behind_are_ended_before_the_slot_runs_again(self) -> None:
        pool = LocalSandbox(LocalSandboxSettings(concurrency=1))
        limits = EXEC_LIMITS.model_copy(update={"processes": 2})
        program = "import os, time\nif os.fork() == 0:\n    time.sleep(60)\nprint('forked')"
        requests = [python_request(f"orphan{run}", program, limits=limits) for run in range(3)]
        assert [result.stdout for result in pool.run(requests)] == [b"forked\n"] * 3


@pytest.mark.skipif(AS_ROOT, reason="already root")
def test_the_local_sandbox_passes_as_root_in_a_container() -> None:
    env = {
        "UV_PROJECT_ENVIRONMENT": "/tmp/venv",
        "UV_PYTHON_DOWNLOADS": "never",
        "UV_LINK_MODE": "copy",
        "UV_CACHE_DIR": "/tmp/uv-cache",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    tests = f"{Path(__file__).relative_to(REPOSITORY)}::TestLocalSandbox"
    command = (
        "uv", "run", "--frozen", "--package", "distillery-sandbox", "--with", "pytest",
        "pytest", "-m", "integration", "-p", "no:cacheprovider", "-q", tests,
    )  # fmt: skip
    result = run_in_container(IMAGE, command, mount=REPOSITORY, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    summary = result.stdout.splitlines()[-1]
    assert " passed" in summary, summary
    assert "skipped" not in summary, summary
