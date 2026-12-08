import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from distillery.sandbox import LocalSandbox, LocalSandboxSettings, SandboxUnavailableError
from distillery.sandbox.jail import landlock_abi, seccomp_filter
from distillery.sandbox.pool import Slots


@pytest.mark.skipif(os.geteuid() == 0, reason="runs as a user without root")
def test_the_pool_refuses_to_start_without_root() -> None:
    with pytest.raises(SandboxUnavailableError, match="root"):
        LocalSandbox(LocalSandboxSettings())


def test_the_kernel_reports_a_landlock_abi() -> None:
    assert landlock_abi() >= 0


def test_the_seccomp_filter_builds_for_this_architecture() -> None:
    seccomp_filter()


def test_slots_are_lent_one_execution_at_a_time() -> None:
    slots = Slots([1, 2])
    assert {slots.take(), slots.take()} == {1, 2}
    slots.give_back(2)
    assert slots.take() == 2


def test_once_every_slot_is_retired_executions_fail_instead_of_waiting() -> None:
    slots = Slots([1, 2])
    slots.take()
    slots.take()
    with ThreadPoolExecutor(max_workers=2) as waiting:
        takers = [waiting.submit(slots.take) for _ in range(2)]
        slots.retire()
        assert not any(taker.done() for taker in takers)
        slots.retire()
        for taker in takers:
            with pytest.raises(SandboxUnavailableError, match="retired"):
                taker.result(timeout=5)
    with pytest.raises(SandboxUnavailableError):
        slots.take()
