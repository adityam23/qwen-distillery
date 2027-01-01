import asyncio
import gc
import logging
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Sequence
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import BaseModel

from distillery.core.api import (
    AttemptId,
    EventType,
    RunId,
    StageKey,
    StageKind,
    StageName,
    StageStatus,
    TeacherCost,
)
from distillery.core.api.plugin import STORE_ENV
from distillery.core.api.program import (
    EXIT_QUOTA_SPENT,
    NO_INPUTS,
    Carried,
    StageInputs,
    StageMessage,
    StagePrograms,
)
from distillery.core.config import store_from_env
from distillery.core.node import supervisor_command
from distillery.core.planner import make_plan
from distillery.core.plugins import load_programs
from distillery.core.run import (
    ArtifactCache,
    Attempt,
    Checkpoints,
    CostBasis,
    CostCategory,
    Plan,
    RunRepository,
    RunState,
    StageCheckpoint,
    StaleAttemptError,
)
from distillery.core.run.layout import RunLayout
from distillery.core.supervisor import (
    QUOTA_SPENT,
    STDERR_TAIL_LINES,
    STDERR_TAIL_WIDTH,
    Supervisor,
    SupervisorSettings,
    main,
)
from distillery.core.testing import (
    FIRST,
    IMAGE,
    SECOND,
    T0,
    FakeBackend,
    InMemoryStore,
    ManualClock,
    RecordingTracker,
    gpu_offer,
    lose_attempt,
    node_environment,
    node_images,
    node_tags,
    noop_graph,
)

RUN = RunId("r1")
FAST = SupervisorSettings(
    heartbeat_interval=timedelta(milliseconds=20),
    max_crash_retries=1,
    exit_grace=timedelta(seconds=2),
)


def _plan(**first_params: float) -> Plan:
    backend = FakeBackend()
    backend.add_offer(gpu_offer())
    graph = noop_graph({"steps": 3, **first_params}, {"steps": 2})
    return make_plan(
        graph,
        run_id=RUN,
        images=node_images(),
        backend=backend,
        programs=load_programs(),
        clock=ManualClock(T0),
    )


def _provisioning(
    stage: StageName, attempt: str, key: str | None
) -> Callable[[RunState], RunState]:
    def change(state: RunState) -> RunState:
        current = state.stage(stage)
        started = Attempt(attempt_id=AttemptId(attempt), started_at=T0)
        return state.with_stage(
            stage,
            current.model_copy(
                update={
                    "status": StageStatus.PROVISIONING,
                    "reason": "",
                    "stage_key": StageKey(key) if key else None,
                    "attempts": (*current.attempts, started),
                }
            ),
        )

    return change


def _supervisor(
    store: InMemoryStore,
    tmp_path: Path,
    stage: StageName = FIRST,
    attempt: str = "a1",
    programs: StagePrograms | None = None,
    tracker: RecordingTracker | None = None,
) -> Supervisor:
    return Supervisor(
        store,
        node_tags(RUN, stage, attempt),
        tmp_path / attempt,
        programs=programs or load_programs(),
        settings=FAST,
        tracker=tracker,
    )


@pytest.fixture
def store() -> InMemoryStore:
    return InMemoryStore()


@pytest.fixture
def repo(store: InMemoryStore) -> RunRepository:
    return RunRepository(store, RUN)


async def _until_running(repo: RunRepository) -> None:
    while repo.state().stage(FIRST).status is not StageStatus.RUNNING:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.1)


def _statuses(repo: RunRepository, stage: StageName) -> list[StageStatus | None]:
    return [e.status for e in repo.events() if e.stage == stage]


def test_successful_attempt_commits_outputs_and_records_each_status(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    assert asyncio.run(_supervisor(store, tmp_path).run()) is StageStatus.SUCCEEDED

    stage = repo.state().stage(FIRST)
    assert stage.status is StageStatus.SUCCEEDED
    attempt = stage.current_attempt
    assert attempt is not None
    assert attempt.outcome is StageStatus.SUCCEEDED
    assert attempt.ended is not None
    assert _statuses(repo, FIRST) == [
        StageStatus.PROVISIONING,
        StageStatus.BOOTSTRAPPING,
        StageStatus.RUNNING,
        StageStatus.FINALIZING,
        StageStatus.SUCCEEDED,
    ]
    assert [e.type for e in repo.events() if e.stage is None] == [EventType.RUN_STARTED]
    assert repo.read_lease(FIRST, AttemptId("a1")) is not None
    manifest = ArtifactCache(store).get(StageKey("k1"))
    assert manifest is not None
    assert [f.path for f in manifest.files] == ["output.json"]


def test_the_stage_run_is_tracked_with_its_metrics_and_outcome(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan(step_seconds=0))
    repo.update(_provisioning(FIRST, "a1", "k1"))
    tracker = RecordingTracker()
    asyncio.run(_supervisor(store, tmp_path, tracker=tracker).run())

    [stage] = tracker.stages
    assert (stage.info.run_id, stage.info.stage, stage.info.attempt_id) == (RUN, FIRST, "a1")
    assert (stage.info.kind, stage.info.stage_key, stage.info.image) == (
        StageKind.NOOP,
        "k1",
        IMAGE,
    )
    assert stage.info.params == {"steps": 3, "step_seconds": 0}
    assert [step for step, _ in stage.metrics] == [1, 2, 3]
    assert stage.metrics[-1][1] == {"loss": 1 / 3}
    assert stage.ended is StageStatus.SUCCEEDED


def test_an_unreachable_tracker_does_not_stop_the_stage(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan(step_seconds=0))
    repo.update(_provisioning(FIRST, "a1", "k1"))
    tracker = RecordingTracker(failing=True)
    status = asyncio.run(_supervisor(store, tmp_path, tracker=tracker).run())
    assert status is StageStatus.SUCCEEDED


def test_next_stage_receives_its_inputs(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    asyncio.run(_supervisor(store, tmp_path).run())
    repo.update(_provisioning(SECOND, "b1", "k2"))
    assert asyncio.run(_supervisor(store, tmp_path, SECOND, "b1").run()) is StageStatus.SUCCEEDED

    cache = ArtifactCache(store)
    first, second = cache.get(StageKey("k1")), cache.get(StageKey("k2"))
    assert first is not None
    assert second is not None
    assert second.input_hashes == (first.content_hash,)
    cache.download(second, tmp_path / "got")
    assert '"inputs": ["first"]' in (tmp_path / "got" / "output.json").read_text()


def test_user_stop_checkpoints_and_a_new_attempt_resumes(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan(steps=50, checkpoint_every=1000, step_seconds=0.02))
    repo.update(_provisioning(FIRST, "a1", "k1"))

    async def stop_while_running() -> StageStatus:
        task = asyncio.create_task(_supervisor(store, tmp_path).run())
        await _until_running(repo)
        repo.update(lambda s: s.model_copy(update={"stop_requested": True}))
        return await task

    assert asyncio.run(stop_while_running()) is StageStatus.STOPPED_USER
    assert StageStatus.CHECKPOINTING in _statuses(repo, FIRST)
    checkpoint = repo.state().stage(FIRST).checkpoint
    assert checkpoint is not None
    step = checkpoint.step
    assert 0 < step < 50

    repo.update(lambda s: s.model_copy(update={"stop_requested": False}))
    repo.update(_provisioning(FIRST, "a2", "k1"))
    tracker = RecordingTracker()
    supervisor = _supervisor(store, tmp_path, attempt="a2", tracker=tracker)
    assert asyncio.run(supervisor.run()) is StageStatus.SUCCEEDED
    [resumed] = tracker.stages
    assert [s for s, _ in resumed.metrics] == list(range(step + 1, 51))
    assert [a.outcome for a in repo.state().stage(FIRST).attempts] == [
        StageStatus.STOPPED_USER,
        StageStatus.SUCCEEDED,
    ]


_LOG_LINES = [f"line {i}" for i in range(STDERR_TAIL_LINES + 5)]
_PROGRESS = ["bar 1%", "bar 100%" + "x" * 2 * STDERR_TAIL_WIDTH]


class _CrashingProgram:
    """Writes a file named after the try into ``output_dir`` and ``_LOG_LINES`` and the
    ``_PROGRESS`` bar to stderr, then exits with ``code``, ``crashes`` times (always, if
    ``None``), then succeeds. With ``orphan_seconds``, it first starts a process that keeps its
    stdout and stderr open that long after it ends. With ``hang_seconds``, it ignores every
    command for that long before it exits. Each try first reports ``reports`` on stdout."""

    implementation_version = "1"
    params_model: type[BaseModel] = BaseModel
    inputs: StageInputs = NO_INPUTS

    def __init__(
        self,
        crashes: int | None = None,
        orphan_seconds: float = 0,
        hang_seconds: float = 0,
        reports: Sequence[StageMessage] = (),
        code: int = 3,
    ) -> None:
        self.crashes = crashes
        self.code = code
        self.reports = [report.model_dump_json() for report in reports]
        self.orphan_seconds = orphan_seconds
        self.hang_seconds = hang_seconds
        self.starts = 0

    def estimate_duration(self, params: BaseModel) -> timedelta:
        return timedelta(seconds=len(type(params).model_fields))

    def check(self, params: BaseModel, inputs: Sequence[StageKind]) -> None:
        pass

    def command(self, context_file: Path) -> list[str]:
        self.starts += 1
        code = self.code if self.crashes is None or self.starts <= self.crashes else 0
        script = (
            "import json, pathlib, subprocess, sys, time\n"
            "subprocess.Popen([sys.executable, '-c', "
            f"'import time; time.sleep({self.orphan_seconds})'])\n"
            "context = json.loads(pathlib.Path(sys.argv[1]).read_text())\n"
            f"(pathlib.Path(context['output_dir']) / 'try-{self.starts}').write_text('x')\n"
            f"print({chr(10).join([*self.reports, 'not json'])!r}, flush=True)\n"
            f"sys.stderr.write({chr(10).join(_LOG_LINES) + chr(10) + chr(13).join(_PROGRESS)!r})\n"
            f"time.sleep({self.hang_seconds})\n"
            f"raise SystemExit({code})\n"
        )
        return [sys.executable, "-c", script, str(context_file)]


def test_crashes_are_retried_then_fail(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    program = _CrashingProgram()
    supervisor = _supervisor(store, tmp_path, programs={StageKind.NOOP: program})
    assert asyncio.run(supervisor.run()) is StageStatus.FAILED
    assert program.starts == 2
    stage = repo.state().stage(FIRST)
    assert stage.status is StageStatus.FAILED
    *bar, unterminated = _PROGRESS
    tail = [*_LOG_LINES, *bar][-STDERR_TAIL_LINES:]
    assert stage.reason == "\n".join(
        ["stage process exited with 3; its last output:", *tail, unterminated[:STDERR_TAIL_WIDTH]]
    )
    assert stage.attempts[-1].ended is not None
    assert stage.attempts[-1].ended.reason == stage.reason


def test_a_stage_whose_teacher_quota_is_spent_ends_stopped_for_the_user_to_resume(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    program = _CrashingProgram(code=EXIT_QUOTA_SPENT)
    supervisor = _supervisor(store, tmp_path, programs={StageKind.NOOP: program})
    assert asyncio.run(supervisor.run()) is StageStatus.STOPPED_QUOTA
    assert program.starts == 1
    stage = repo.state().stage(FIRST)
    assert (stage.status, stage.reason) == (StageStatus.STOPPED_QUOTA, QUOTA_SPENT)
    assert stage.status.is_resumable


def test_the_input_files_the_last_try_carried_are_committed_without_being_downloaded(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    asyncio.run(_supervisor(store, tmp_path).run())
    repo.update(_provisioning(SECOND, "b1", "k2"))
    given = tmp_path / "b1" / "inputs" / FIRST
    program = _CrashingProgram(crashes=1, reports=[Carried(paths=(given / "output.json",))])
    program.inputs = StageInputs(unread=("*.json",))
    supervisor = _supervisor(store, tmp_path, SECOND, "b1", programs={StageKind.NOOP: program})
    assert asyncio.run(supervisor.run()) is StageStatus.SUCCEEDED
    assert not (given / "output.json").exists()
    second = ArtifactCache(store).get(StageKey("k2"))
    assert second is not None
    assert [(f.path, f.stored_in) for f in second.files] == [
        ("output.json", StageKey("k1")),
        ("try-2", None),
    ]


def test_a_stage_that_carries_what_is_not_an_input_file_fails(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    program = _CrashingProgram(crashes=0, reports=[Carried(paths=(tmp_path / "nowhere",))])
    supervisor = _supervisor(store, tmp_path, programs={StageKind.NOOP: program})
    assert asyncio.run(supervisor.run()) is StageStatus.FAILED
    assert repo.state().stage(FIRST).reason == (
        f"cannot commit the outputs of first: carried {tmp_path / 'nowhere'}, which is not a "
        "file of an input"
    )


def test_teacher_costs_the_stage_reports_are_booked_in_the_ledger_by_source(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    deepseek = TeacherCost(amount_usd=Decimal("0.0123"), source="openai_compatible deepseek")
    inkling = TeacherCost(amount_usd=Decimal("0.5"), source="openai_compatible inkling")
    program = _CrashingProgram(crashes=1, reports=[deepseek, inkling, deepseek])
    supervisor = _supervisor(store, tmp_path, programs={StageKind.NOOP: program})
    assert asyncio.run(supervisor.run()) is StageStatus.SUCCEEDED
    entries = repo.ledger.read()
    assert {(e.category, e.basis, e.attempt_id) for e in entries} == {
        (CostCategory.TEACHER, CostBasis.MEASURED, "a1")
    }
    booked: dict[str, Decimal] = {}
    for entry in entries:
        booked[entry.source] = booked.get(entry.source, Decimal()) + entry.amount_usd
    assert booked == {deepseek.source: 4 * deepseek.amount_usd, inkling.source: Decimal(1)}
    names = [info.key.rsplit("/", 1)[-1] for info in store.list(RunLayout(RUN).ledger)]
    assert names == [f"first.a1.teacher.{n:06d}.json" for n in range(1, len(entries) + 1)]


def test_what_the_node_logs_is_uploaded_in_segments(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    program = _CrashingProgram(crashes=1)
    supervisor = _supervisor(store, tmp_path, programs={StageKind.NOOP: program})
    logging.getLogger("distillery.core.supervisor").addHandler(supervisor.log_handler)
    try:
        assert asyncio.run(supervisor.run()) is StageStatus.SUCCEEDED
    finally:
        logging.getLogger("distillery.core.supervisor").removeHandler(supervisor.log_handler)
    segments = list(store.list(f"{RunLayout(RUN).root}logs/first/a1/"))
    assert [info.key.rsplit("/", 1)[-1] for info in segments] == [
        f"{n:06d}.log" for n in range(1, len(segments) + 1)
    ]
    text = b"".join(store.get(info.key)[0].read() for info in segments).decode()
    assert text.count(_LOG_LINES[-1]) == 2
    assert "stage process exited with 3 (crash 1)" in text


def test_processes_the_stage_started_end_with_it(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    program = _CrashingProgram(orphan_seconds=30)
    supervisor = _supervisor(store, tmp_path, programs={StageKind.NOOP: program})
    started = time.monotonic()
    assert asyncio.run(supervisor.run()) is StageStatus.FAILED
    assert time.monotonic() - started < 10


def test_a_stage_that_ignores_a_stop_is_killed_after_the_grace_period(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    program = _CrashingProgram(hang_seconds=30)
    supervisor = _supervisor(store, tmp_path, programs={StageKind.NOOP: program})

    async def stop_while_running() -> StageStatus:
        task = asyncio.create_task(supervisor.run())
        await _until_running(repo)
        repo.update(lambda s: s.model_copy(update={"stop_requested": True}))
        return await task

    started = time.monotonic()
    assert asyncio.run(stop_while_running()) is StageStatus.STOPPED_USER
    assert time.monotonic() - started < 10
    reason = repo.state().stage(FIRST).reason
    assert reason.startswith(
        "stage process did not checkpoint and exit within 0:00:02 of the request and was "
        "killed; its last output:\n"
    )
    assert reason.endswith(_PROGRESS[-1][:STDERR_TAIL_WIDTH])


def test_a_retried_stage_commits_only_its_last_try_outputs(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    program = _CrashingProgram(crashes=1)
    supervisor = _supervisor(store, tmp_path, programs={StageKind.NOOP: program})
    assert asyncio.run(supervisor.run()) is StageStatus.SUCCEEDED
    manifest = ArtifactCache(store).get(StageKey("k1"))
    assert manifest is not None
    assert [f.path for f in manifest.files] == ["try-2"]


def test_stop_before_the_stage_starts_ends_without_running_it(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    repo.update(lambda s: s.model_copy(update={"stop_requested": True}))
    tracker = RecordingTracker()
    supervisor = _supervisor(store, tmp_path, tracker=tracker)
    assert asyncio.run(supervisor.run()) is StageStatus.STOPPED_USER
    assert all(s < 3 for stage in tracker.stages for s, _ in stage.metrics)


def test_a_node_asked_to_stop_hands_the_stage_back_to_continue_from_its_checkpoint(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan(steps=50, checkpoint_every=1000, step_seconds=0.02))
    repo.update(_provisioning(FIRST, "a1", "k1"))
    tracker = RecordingTracker()
    supervisor = _supervisor(store, tmp_path, tracker=tracker)

    async def preempt_while_running() -> StageStatus:
        task = asyncio.create_task(supervisor.run())
        await _until_running(repo)
        supervisor.request_exit(StageStatus.PREEMPTED)
        return await task

    assert asyncio.run(preempt_while_running()) is StageStatus.PREEMPTED
    stage = repo.state().stage(FIRST)
    assert stage.status is StageStatus.PENDING
    assert stage.checkpoint is not None
    assert stage.checkpoint.attempt_id == "a1"
    ended = stage.attempts[-1].ended
    assert ended is not None
    assert (ended.outcome, ended.reason) == (StageStatus.PREEMPTED, "the node was asked to stop")
    assert [s.ended for s in tracker.stages] == [StageStatus.PREEMPTED]


def test_a_node_asked_to_stop_before_any_checkpoint_fails_the_stage(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    program = _CrashingProgram(hang_seconds=60)
    supervisor = _supervisor(store, tmp_path, programs={StageKind.NOOP: program})

    async def preempt_while_running() -> StageStatus:
        task = asyncio.create_task(supervisor.run())
        await _until_running(repo)
        supervisor.request_exit(StageStatus.PREEMPTED)
        return await task

    assert asyncio.run(preempt_while_running()) is StageStatus.FAILED
    stage = repo.state().stage(FIRST)
    assert stage.status is StageStatus.FAILED
    assert stage.reason.startswith("the node was asked to stop before the stage saved a checkpoint")


def test_a_stage_that_finishes_while_asked_to_stop_commits_its_outputs(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    program = _CrashingProgram(crashes=0, hang_seconds=0.5)
    supervisor = _supervisor(store, tmp_path, programs={StageKind.NOOP: program})

    async def stop_while_running() -> StageStatus:
        task = asyncio.create_task(supervisor.run())
        await _until_running(repo)
        supervisor.request_exit(StageStatus.PREEMPTED)
        return await task

    assert asyncio.run(stop_while_running()) is StageStatus.SUCCEEDED
    assert ArtifactCache(store).get(StageKey("k1")) is not None


@pytest.mark.parametrize(("stage", "key"), [(SECOND, "k2"), (FIRST, None)])
def test_missing_input_or_key_fails_without_running(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path, stage: StageName, key: str | None
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(stage, "a1", key))
    assert asyncio.run(_supervisor(store, tmp_path, stage).run()) is StageStatus.FAILED
    assert _statuses(repo, stage) == [
        StageStatus.PROVISIONING,
        StageStatus.BOOTSTRAPPING,
        StageStatus.FAILED,
    ]
    assert repo.state().stage(stage).reason.startswith(f"cannot start {stage}: ")


def test_superseded_attempt_gives_up(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan())
    repo.update(_provisioning(FIRST, "a1", "k1"))
    repo.update(_provisioning(FIRST, "a2", "k1"))
    with pytest.raises(StaleAttemptError):
        asyncio.run(_supervisor(store, tmp_path, attempt="a1").run())


def test_an_attempt_superseded_while_running_stops_writing_to_the_stage(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan(steps=1000, step_seconds=0.02))
    repo.update(_provisioning(FIRST, "a1", "k1"))

    async def supersede_while_running() -> None:
        task = asyncio.create_task(_supervisor(store, tmp_path).run())
        await _until_running(repo)
        lose_attempt(repo, FIRST, "a1")
        repo.update(_provisioning(FIRST, "a2", "k1"))
        with pytest.raises(StaleAttemptError):
            await task

    asyncio.run(asyncio.wait_for(supersede_while_running(), timeout=10))
    checkpoint = repo.state().stage(FIRST).checkpoint
    time.sleep(0.2)
    assert repo.state().stage(FIRST).checkpoint == checkpoint
    assert repo.state().stage(FIRST).status is StageStatus.PROVISIONING


def test_cancelling_the_supervisor_kills_the_stage_like_a_preemption(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan(steps=1000, step_seconds=0.02))
    repo.update(_provisioning(FIRST, "a1", "k1"))

    async def preempt_while_running() -> None:
        task = asyncio.create_task(_supervisor(store, tmp_path).run())
        await _until_running(repo)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(preempt_while_running(), timeout=10))
    assert repo.state().stage(FIRST).status is StageStatus.RUNNING


def _node_args(workdir: Path) -> list[str]:
    """What the watcher starts a node with for attempt ``a1`` of ``first``, without the program."""
    return [*supervisor_command(node_tags(RUN, FIRST, "a1"))[1:], "--workdir", str(workdir)]


def _main(
    store: InMemoryStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    tracker: RecordingTracker | None = None,
) -> int:
    for name, value in node_environment(store, tracker).secret_env.items():
        monkeypatch.setenv(name, value.get_secret_value())
    return main(_node_args(tmp_path))


def test_the_node_command_supervises_its_attempt(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.create(_plan(step_seconds=0))
    repo.update(_provisioning(FIRST, "a1", "k1"))
    tracker = RecordingTracker()
    assert _main(store, tmp_path, monkeypatch, tracker) == 0
    assert repo.state().stage(FIRST).status is StageStatus.SUCCEEDED
    assert [s.ended for s in tracker.stages] == [StageStatus.SUCCEEDED]


def test_the_node_command_hands_the_stage_back_on_sigterm(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.create(_plan(steps=200, checkpoint_every=1000, step_seconds=0.02))
    repo.update(_provisioning(FIRST, "a1", "k1"))

    def terminate_once_running() -> None:
        while repo.state().stage(FIRST).status is not StageStatus.RUNNING:
            time.sleep(0.01)
        time.sleep(0.1)
        os.kill(os.getpid(), signal.SIGTERM)

    threading.Thread(target=terminate_once_running, daemon=True).start()
    assert _main(store, tmp_path, monkeypatch) == 0
    stage = repo.state().stage(FIRST)
    assert stage.status is StageStatus.PENDING
    assert stage.attempts[-1].outcome is StageStatus.PREEMPTED


def test_the_node_command_gives_up_an_attempt_that_is_not_current(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo.create(_plan())
    assert _main(store, tmp_path, monkeypatch) == 1


def test_the_node_command_needs_its_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv(STORE_ENV, raising=False)
    assert main(_node_args(tmp_path)) == 1
    assert "DISTILLERY_STORE is not set" in caplog.text


def test_a_node_cannot_reach_a_store_that_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    section = node_environment(InMemoryStore()).secret_env[STORE_ENV].get_secret_value()
    gc.collect()
    monkeypatch.setenv(STORE_ENV, section)
    with pytest.raises(LookupError, match="no InMemoryStore"):
        store_from_env(os.environ)


def test_only_the_latest_uploaded_checkpoint_stays_on_disk(
    store: InMemoryStore, repo: RunRepository, tmp_path: Path
) -> None:
    repo.create(_plan(steps=12, checkpoint_every=1))
    repo.update(_provisioning(FIRST, "a1", "k1"))
    assert asyncio.run(_supervisor(store, tmp_path).run()) is StageStatus.SUCCEEDED
    latest = repo.state().stage(FIRST).checkpoint
    assert latest is not None
    on_disk = sorted(p.name for p in (tmp_path / "a1" / "checkpoints").iterdir())
    assert on_disk == [f"{latest.step:012d}"]


def test_an_attempt_that_started_over_keeps_the_newer_stored_checkpoint(
    store: InMemoryStore,
    repo: RunRepository,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The stored checkpoint of step 50 makes the stage start again from step 0, so every
    checkpoint the new attempt reports is older than the stored one."""
    repo.create(_plan(steps=4, checkpoint_every=1))
    repo.update(_provisioning(FIRST, "a0", "k0"))
    stored = tmp_path / "stored"
    stored.mkdir()
    (stored / "state.json").write_text('{"step": 0}')
    assert Checkpoints(repo, FIRST).save(AttemptId("a0"), 50, stored)
    lose_attempt(repo, FIRST, "a0")
    repo.update(_provisioning(FIRST, "a1", "k1"))
    assert asyncio.run(_supervisor(store, tmp_path).run()) is StageStatus.SUCCEEDED
    assert repo.state().stage(FIRST).checkpoint == StageCheckpoint(
        attempt_id=AttemptId("a0"), step=50
    )
    assert "is no newer than it" in caplog.text
