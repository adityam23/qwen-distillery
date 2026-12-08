import os

import pytest

from distillery.sandbox import LocalSandbox, LocalSandboxSettings, SandboxUnavailableError
from distillery.sandbox.jail import landlock_abi, seccomp_filter


@pytest.mark.skipif(os.geteuid() == 0, reason="runs as a user without root")
def test_the_pool_refuses_to_start_without_root() -> None:
    with pytest.raises(SandboxUnavailableError, match="root"):
        LocalSandbox(LocalSandboxSettings())


def test_the_kernel_reports_a_landlock_abi() -> None:
    assert landlock_abi() >= 0


def test_the_seccomp_filter_builds_for_this_architecture() -> None:
    seccomp_filter()
