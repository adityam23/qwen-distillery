import pytest

from distillery.core.api import StageStatus
from distillery.core.selftest import FIRST, SECOND, run_local, selftest_graph
from distillery.core.service import RunView


def test_selftest_graph_is_two_gpu_noop_stages() -> None:
    graph = selftest_graph(step_seconds=0.5)
    first, second = graph.stages
    assert (first.name, second.name) == (FIRST, SECOND)
    assert second.needs == (FIRST,)
    assert first.resources.gpu_count == second.resources.gpu_count == 1
    assert first.params["step_seconds"] == 0.5


def test_local_selftest_recovers_from_a_preemption() -> None:
    seen: list[RunView] = []
    view = run_local(preempt=True, step_seconds=0.01, on_change=seen.append)
    assert not view.active
    first = view.state.stage(FIRST)
    assert [a.outcome for a in first.attempts] == [StageStatus.PREEMPTED, StageStatus.SUCCEEDED]
    assert view.state.stage(SECOND).status is StageStatus.SUCCEEDED
    assert seen[-1] == view
    assert len(seen) > 2


def test_local_selftest_without_preemption_runs_each_stage_once() -> None:
    view = run_local(step_seconds=0)
    assert [len(s.attempts) for s in view.state.stages.values()] == [1, 1]


def test_local_selftest_times_out() -> None:
    with pytest.raises(TimeoutError, match="did not finish"):
        run_local(step_seconds=1, timeout=0)
