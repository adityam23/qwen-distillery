"""Sample offers, stage graphs, events, tracked stages, stage process contexts and sandbox
executions shaped like what the platform sees.

Every test that needs an offer, a pipeline, an event, a stage's tracking labels or a stage
process's context builds it here, so a change to what a real backend offers is made once.
"""

import io
import shutil
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Final, TextIO

from pydantic import JsonValue

from distillery.core.api.backend import NodeLaunch, NodeTags, Offer, ResourceRequirement
from distillery.core.api.events import EventType, RunEvent
from distillery.core.api.ids import AttemptId, RunId, StageKey, StageName
from distillery.core.api.program import (
    Carried,
    StageChannel,
    StageContext,
    StageMessage,
    StageRun,
    parse_message,
)
from distillery.core.api.sandbox import ExecLimits, ExecRequest
from distillery.core.api.stage import StageKind, StageStatus
from distillery.core.api.tracker import StageRunInfo
from distillery.core.run.plan import NodeImage, NodeImageOf, StageGraph, StageSpec

FIRST: Final = StageName("first")
SECOND: Final = StageName("second")
RUN_ID: Final = RunId("r1")
ONE_GPU: Final = ResourceRequirement(gpu_count=1)
NO_GPU: Final = ResourceRequirement(gpu_count=0)


def gpu_offer(
    offer_id: str = "gpu",
    price: str = "0.10",
    *,
    gpu_type: str = "FAKE",
    gpu_count: int = 1,
    gpu_memory_gb: int = 24,
    backend: str = "fake",
) -> Offer:
    """An on-demand GPU offer."""
    return Offer(
        backend=backend,
        offer_id=offer_id,
        gpu_type=gpu_type,
        gpu_count=gpu_count,
        gpu_memory_gb=gpu_memory_gb,
        price_per_hour=Decimal(price),
        interruptible=False,
    )


def cpu_offer(offer_id: str = "cpu", price: str = "0.06", *, backend: str = "fake") -> Offer:
    """An on-demand CPU offer."""
    return Offer(
        backend=backend,
        offer_id=offer_id,
        gpu_type=None,
        gpu_count=0,
        gpu_memory_gb=0,
        price_per_hour=Decimal(price),
        interruptible=False,
    )


def noop_graph(
    first: dict[str, JsonValue] | None = None, second: dict[str, JsonValue] | None = None
) -> StageGraph:
    """``FIRST`` then ``SECOND``, two noop stages on one GPU each, with the given params."""
    return StageGraph(
        stages=(
            StageSpec(name=FIRST, kind=StageKind.NOOP, params=first or {}, resources=ONE_GPU),
            StageSpec(
                name=SECOND,
                kind=StageKind.NOOP,
                params=second or {},
                needs=(FIRST,),
                resources=ONE_GPU,
            ),
        )
    )


IMAGE: Final = "img@sha256:abc"


"""The node image of sample plans and tracked runs."""


def node_images(image: str = IMAGE, min_cuda_version: str | None = None) -> NodeImageOf:
    """The same node image for every stage kind."""
    node_image = NodeImage(image=image, min_cuda_version=min_cuda_version)
    return lambda _kind: node_image


def no_node_images(_kind: StageKind) -> NodeImage | None:
    """A config that sets no node image for any stage kind."""
    return None


def stage_context(
    directory: Path,
    params: Mapping[str, JsonValue] | None = None,
    *,
    inputs: Mapping[str, Path] | None = None,
    resume_from: Path | None = None,
) -> StageContext:
    """The context a supervisor gives a stage process whose node work directory is
    ``directory``."""
    return StageContext(
        params=dict(params or {}),
        inputs=dict(inputs or {}),
        output_dir=directory / "out",
        checkpoint_dir=directory / "ckpt",
        resume_from=resume_from,
    )


class _StoppingChannel(StageChannel):
    """A stage process's channel whose supervisor asks it to checkpoint and exit at every turn,
    for testing how a stage stops without racing the channel's reader."""

    def __init__(self, stdout: TextIO) -> None:
        super().__init__(io.StringIO(), stdout)

    def stop_requested(self) -> bool:
        return True


def stage_channel(stdout: TextIO, *, stopping: bool = False, commands: str = "") -> StageChannel:
    """A stage process's channel that reports to ``stdout``: one whose supervisor asks it to stop
    at every turn when ``stopping``, else one that reads ``commands``."""
    return _StoppingChannel(stdout) if stopping else StageChannel(io.StringIO(commands), stdout)


def stage_messages(stdout: str) -> list[StageMessage]:
    """The reports a stage process wrote to ``stdout``, one per line."""
    return [parse_message(line) for line in stdout.splitlines()]


def run_stage(
    run: StageRun, context: StageContext, *, stopping: bool = False
) -> tuple[int, list[StageMessage]]:
    """Run a stage in this process with a ``stage_channel``, in an output directory created as
    the supervisor creates it, and return its exit code and reports. Once it exits 0, the input
    files it carried are copied into its output directory, where a stage that needs it finds
    them."""
    context.output_dir.mkdir(parents=True, exist_ok=True)
    stdout = io.StringIO()
    code = run(context, stage_channel(stdout, stopping=stopping))
    messages = stage_messages(stdout.getvalue())
    if code == 0:
        roots = list(context.inputs.values())
        for message in messages:
            for path in message.paths if isinstance(message, Carried) else ():
                root = next(root for root in roots if path.is_relative_to(root))
                target = context.output_dir / path.relative_to(root)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target)
    return code, messages


def stage_run_info(
    run_id: RunId = RUN_ID,
    stage: StageName = FIRST,
    attempt: str = "a1",
    params: Mapping[str, JsonValue] | None = None,
) -> StageRunInfo:
    """The labels of a noop stage's tracked run, as a supervisor sends them."""
    return StageRunInfo(
        run_id=run_id,
        stage=stage,
        attempt_id=AttemptId(attempt),
        kind=StageKind.NOOP,
        stage_key=StageKey("k1"),
        image=IMAGE,
        params=params or {},
    )


def node_tags(run_id: RunId = RUN_ID, stage: StageName = FIRST, attempt: str = "a1") -> NodeTags:
    """The tags of the node that runs ``attempt`` of ``stage``."""
    return NodeTags(run_id=run_id, stage=stage, attempt_id=AttemptId(attempt))


def node_launch(
    run_id: RunId = RUN_ID,
    stage: StageName = FIRST,
    attempt: str = "a1",
    *,
    image: str = "img",
    command: tuple[str, ...] = ("true",),
) -> NodeLaunch:
    """What a backend starts on the node that runs ``attempt`` of ``stage``."""
    return NodeLaunch(image=image, command=command, tags=node_tags(run_id, stage, attempt))


T0: Final = datetime(2026, 1, 1, tzinfo=UTC)
"""When sample events happen, and where a ``ManualClock`` starts."""


def run_event(event_type: EventType, run_id: RunId = RUN_ID, message: str = "") -> RunEvent:
    """An event of the whole run, such as ``run_failed``."""
    return RunEvent(time=T0, type=event_type, run_id=run_id, message=message)


def stage_event(status: StageStatus, run_id: RunId = RUN_ID, message: str = "") -> RunEvent:
    """``FIRST`` changing to ``status``."""
    return RunEvent(
        time=T0,
        type=EventType.STAGE_STATUS_CHANGED,
        run_id=run_id,
        stage=FIRST,
        status=status,
        message=message,
    )


def every_event(run_id: RunId = RUN_ID) -> list[RunEvent]:
    """One event of each name a notifier can be sent."""
    run_wide = [run_event(t, run_id) for t in EventType if t is not EventType.STAGE_STATUS_CHANGED]
    return [*run_wide, *(stage_event(s, run_id) for s in StageStatus)]


EXEC_LIMITS: Final = ExecLimits(
    cpu_seconds=5,
    wall_seconds=10,
    memory_bytes=512 * 2**20,
    processes=16,
    output_bytes=2**20,
    file_bytes=2**20,
)
"""Limits loose enough for any test program to run within."""


def python_request(
    request_id: str,
    program: str,
    *,
    files: Mapping[str, bytes] | None = None,
    stdin: str | None = None,
    limits: ExecLimits = EXEC_LIMITS,
) -> ExecRequest:
    """An execution of the Python source ``program`` as ``main.py``, next to ``files``, by the
    interpreter running the tests."""
    return ExecRequest(
        id=request_id,
        command=(sys.executable, "-I", "main.py"),
        files={"main.py": program.encode(), **(files or {})},
        stdin=stdin,
        limits=limits,
    )
