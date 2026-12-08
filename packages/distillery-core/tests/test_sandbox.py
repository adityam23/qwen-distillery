import pytest
from pydantic import ValidationError

from distillery.core.api import ExecRequest, SandboxPool
from distillery.core.testing import EXEC_LIMITS, SubprocessPool
from distillery.core.testing.contracts import SandboxPoolContract


class TestSubprocessPool(SandboxPoolContract):
    @pytest.fixture
    def pool(self) -> SandboxPool:
        return SubprocessPool()


@pytest.mark.parametrize("name", ["", "/etc/passwd", "../outside", "data/../../outside"])
def test_a_file_outside_the_scratch_directory_is_refused(name: str) -> None:
    with pytest.raises(ValidationError, match="scratch directory"):
        ExecRequest(id="r", command=("true",), files={name: b""}, limits=EXEC_LIMITS)


def test_stdin_must_name_a_file_of_the_request() -> None:
    with pytest.raises(ValidationError, match="stdin"):
        ExecRequest(id="r", command=("cat",), stdin="missing", limits=EXEC_LIMITS)
