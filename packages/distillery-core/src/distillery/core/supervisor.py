"""The stage supervisor: the one long-lived platform process on a stage node (ADR-0010, ADR-0032).

It claims its attempt, keeps the heartbeat lease fresh, downloads inputs and the latest
checkpoint, runs the stage program as a child process, uploads checkpoints in the background as
the child reports them, so no upload holds the child up, sends its metrics to the tracker if
there is one (ADR-0018), books the teacher costs the child reports in the run's ledger, and
commits the outputs. Store, backend and tracker calls are
synchronous (ADR-0005) and run in threads so the heartbeat never waits on them.

Every write to ``state.json`` is a transition on behalf of this attempt. If another actor has
moved the stage on (for example the watcher declared this node lost), the transition raises
``StaleAttemptError`` and the supervisor stops its child and gives up. It also checks on every
heartbeat and before every checkpoint, so a node that outlives its attempt stops writing to
the stage within one heartbeat.
"""

import argparse
import asyncio
import contextlib
import logging
import os
import re
import shutil
import tempfile
from collections import deque
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from pydantic import ValidationError

from distillery.core.api.backend import NodeTags
from distillery.core.api.clock import Clock, system_clock
from distillery.core.api.execution import kill_session
from distillery.core.api.ids import AttemptId, RunId, StageName
from distillery.core.api.program import (
    CheckpointSaved,
    Command,
    CommandName,
    StageContext,
    StageProgram,
    StagePrograms,
    TeacherCost,
    parse_message,
)
from distillery.core.api.stage import ACTIVE_STATUSES, StageStatus
from distillery.core.api.store import ArtifactStore
from distillery.core.api.tracker import StageRunInfo, Tracker
from distillery.core.config import ConfigError, store_from_env, tracker_from_env
from distillery.core.plugins import load_programs
from distillery.core.run.artifacts import ArtifactCache, ArtifactManifest, InputMissingError
from distillery.core.run.checkpoints import Checkpoints
from distillery.core.run.ledger import CostBasis, CostCategory, LedgerEntry
from distillery.core.run.repository import RunRepository
from distillery.core.run.state import RunState, StaleAttemptError
from distillery.core.tracking import StageTracking

_log = logging.getLogger(__name__)

STDERR_TAIL_LINES = 20
"""How many of the last lines a failed stage process wrote to stderr its attempt records."""
STDERR_TAIL_WIDTH = 300
"""How many characters of each of those lines are kept."""
_EXIT_POLL_SECONDS = 0.05


@dataclass(frozen=True, slots=True)
class SupervisorSettings:
    heartbeat_interval: timedelta = timedelta(seconds=30)
    """How often the lease is rewritten and ``stop_requested`` is checked."""
    max_crash_retries: int = 2
    """How often a crashed stage process is restarted from its last checkpoint before the
    attempt fails."""
    exit_grace: timedelta = timedelta(minutes=10)
    """How long a stage process asked to checkpoint and exit has to do so before it is
    killed."""


def main(argv: Sequence[str] | None = None) -> int:
    """``distillery-supervisor``: supervise one attempt on this node, against the store the
    watcher named in the environment. Exits 0 once the attempt's outcome is recorded."""
    parser = argparse.ArgumentParser(
        prog="distillery-supervisor", description="Supervise one stage attempt on this node."
    )
    parser.add_argument("--run", required=True)
    parser.add_argument("--stage", required=True)
    parser.add_argument("--attempt", required=True)
    parser.add_argument(
        "--workdir",
        type=Path,
        default=Path(tempfile.gettempdir()) / "distillery",
        help="Where inputs, checkpoints and outputs are kept on the node.",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    tags = NodeTags(
        run_id=RunId(args.run), stage=StageName(args.stage), attempt_id=AttemptId(args.attempt)
    )
    try:
        status = asyncio.run(
            run_node(tags, args.workdir / tags.attempt_id, os.environ, programs=load_programs())
        )
    except ConfigError as error:
        _log.error("%s", error)
        return 1
    except StaleAttemptError as error:
        _log.error("this attempt is no longer the stage's current one: %s", error)
        return 1
    _log.info("%s/%s ended %s", tags.run_id, tags.stage, status)
    return 0


async def run_node(
    tags: NodeTags,
    workdir: Path,
    environ: Mapping[str, str],
    *,
    programs: StagePrograms,
    settings: SupervisorSettings | None = None,
    clock: Clock = system_clock,
) -> StageStatus:
    """Supervise the attempt ``tags`` names against the store and tracker the watcher put in
    ``environ``, and return the status it ended in. What every node runs, real or in-process.

    Raises ``ConfigError`` if ``environ`` names no usable store, and ``StaleAttemptError`` if the
    attempt is not, or stops being, the stage's current one.
    """
    supervisor = Supervisor(
        store_from_env(environ),
        tags,
        workdir,
        programs=programs,
        settings=settings,
        tracker=tracker_from_env(environ),
        clock=clock,
    )
    return await supervisor.run()


class Supervisor:
    def __init__(
        self,
        store: ArtifactStore,
        tags: NodeTags,
        workdir: Path,
        *,
        programs: StagePrograms,
        settings: SupervisorSettings | None = None,
        tracker: Tracker | None = None,
        clock: Clock = system_clock,
    ) -> None:
        self._tags = tags
        self._workdir = workdir
        self._programs = programs
        self._settings = settings or SupervisorSettings()
        self._tracker = tracker
        self._tracking = StageTracking()
        self._repo = RunRepository(store, tags.run_id, clock=clock)
        self._cache = ArtifactCache(store, clock)
        self._checkpoints = Checkpoints(self._repo, tags.stage)
        self._clock = clock
        self._exit_reason: StageStatus | None = None
        self._exit_sent = False
        self._superseded = False
        self._process: asyncio.subprocess.Process | None = None
        self._exit_task: asyncio.Task[None] | None = None
        self._overdue_kill: asyncio.Task[None] | None = None
        self._exit_overdue = False
        """The stage process did not exit within ``exit_grace`` of the exit request."""
        self._resume_from: Path | None = None
        """The latest uploaded checkpoint, kept on disk for a crashed child to continue from."""
        self._pending: CheckpointSaved | None = None
        """The newest checkpoint the child reported that is not yet being uploaded."""
        self._on_disk: list[Path] = []
        """The checkpoint directories on disk, oldest first."""
        self._uploader: asyncio.Task[None] | None = None
        self._teacher_costs = 0
        """How many teacher costs the stage reported in this attempt, which names the next."""

    async def run(self) -> StageStatus:
        """Run the attempt to its end and return the status it ended in.

        Raises ``StaleAttemptError`` if the attempt is not, or stops being, the stage's
        current attempt.
        """
        await self._move(StageStatus.BOOTSTRAPPING, expected={StageStatus.PROVISIONING})
        heartbeat = asyncio.create_task(self._heartbeat())
        try:
            return await self._supervise()
        finally:
            for task in (heartbeat, self._uploader, self._exit_task, self._overdue_kill):
                if task is not None:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
            await self._kill_child()
            await self._tracking.close()

    def request_exit(self, reason: StageStatus) -> None:
        """Ask the stage to checkpoint and exit, ending the attempt as ``reason``. A stage
        process that has not exited ``exit_grace`` after the request is killed.

        Used for a user stop, and later for budget and degradation exits and SIGTERM. Must be
        called from the supervisor's event loop. Only the first request counts.
        """
        if self._exit_reason is not None:
            return
        self._exit_reason = reason
        self._exit_task = asyncio.create_task(self._begin_exit())

    async def _supervise(self) -> StageStatus:
        plan = await asyncio.to_thread(self._repo.plan)
        state = await asyncio.to_thread(self._repo.state)
        spec = plan.graph.stage(self._tags.stage)
        stage_key = state.stage(spec.name).stage_key
        if stage_key is None:
            return await self._fail(f"cannot start {spec.name}: it has no stage key")
        self._tracking = await StageTracking.open(
            self._tracker,
            StageRunInfo(
                run_id=self._tags.run_id,
                stage=spec.name,
                attempt_id=self._tags.attempt_id,
                kind=spec.kind,
                stage_key=stage_key,
                image=plan.placements[spec.name].image,
                params=spec.params,
            ),
        )
        try:
            manifests = await asyncio.to_thread(self._cache.inputs, spec, state)
        except InputMissingError as error:
            return await self._fail(f"cannot start {spec.name}: {error}")
        inputs = await asyncio.to_thread(self._download_inputs, manifests)
        resume_dir = self._workdir / "resume"
        if await asyncio.to_thread(self._checkpoints.download_latest, resume_dir) is not None:
            self._resume_from = resume_dir
            self._on_disk.append(resume_dir)
        await self._move(StageStatus.RUNNING, expected={StageStatus.BOOTSTRAPPING})

        program = self._programs[spec.kind]
        crashes = 0
        stderr_tail = ""
        while self._exit_reason is None and not self._superseded:
            context = StageContext(
                params=spec.params,
                inputs=inputs,
                output_dir=self._workdir / "output",
                checkpoint_dir=self._workdir / "checkpoints",
                resume_from=self._resume_from,
            )
            await asyncio.to_thread(_empty_dir, context.output_dir)
            code, stderr_tail = await self._run_child(program, context)
            if self._exit_reason is not None or self._superseded:
                break
            if code == 0:
                await self._move(StageStatus.FINALIZING, expected={StageStatus.RUNNING})
                await asyncio.to_thread(
                    self._cache.commit,
                    stage_key,
                    context.output_dir,
                    kind=spec.kind,
                    inputs=manifests,
                    run_id=self._tags.run_id,
                    stage=spec.name,
                )
                return await self._end(StageStatus.SUCCEEDED)
            crashes += 1
            _log.warning("stage process exited with %s (crash %s)", code, crashes)
            if crashes > self._settings.max_crash_retries:
                return await self._fail(
                    _with_output(f"stage process exited with {code}", stderr_tail)
                )
        if self._exit_reason is None:
            raise StaleAttemptError(f"{spec.name}/{self._tags.attempt_id} was superseded")
        reason = ""
        if self._exit_overdue:
            reason = _with_output(
                "stage process did not checkpoint and exit within "
                f"{self._settings.exit_grace} of the request and was killed",
                stderr_tail,
            )
        return await self._end(self._exit_reason, reason=reason)

    def _download_inputs(self, manifests: Mapping[StageName, ArtifactManifest]) -> dict[str, Path]:
        inputs: dict[str, Path] = {}
        for need, manifest in manifests.items():
            inputs[need] = self._workdir / "inputs" / need
            self._cache.download(manifest, inputs[need])
        return inputs

    async def _run_child(self, program: StageProgram, context: StageContext) -> tuple[int, str]:
        """Runs the stage process to its end, handling its reports as they come, then kills what
        is left of its session. Returns its exit code and the tail of what it wrote to stderr,
        which is relayed to this process's stderr as it comes. A process it started that left
        its session and keeps its output open holds this up."""
        context_file = self._workdir / "context.json"
        context_file.parent.mkdir(parents=True, exist_ok=True)
        context_file.write_text(context.model_dump_json())
        process = await asyncio.create_subprocess_exec(
            *program.command(context_file),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        assert process.stdout is not None
        assert process.stderr is not None
        stderr = _StderrTail()
        readers = [
            asyncio.create_task(self._read_reports(process.stdout)),
            asyncio.create_task(stderr.relay(process.stderr)),
        ]
        self._process = process
        self._exit_sent = False
        if self._exit_reason is not None:
            await self._begin_exit()
        code = await _exited(process)
        kill_session(process.pid)
        await asyncio.gather(*readers)
        self._process = None
        if self._uploader is not None:
            await self._uploader
        return code, stderr.text()

    async def _read_reports(self, stdout: asyncio.StreamReader) -> None:
        async for line in stdout:
            await self._handle(line)

    async def _handle(self, line: bytes) -> None:
        try:
            message = parse_message(line)
        except ValidationError:
            _log.warning("ignoring malformed stage message %r", line)
            return
        if isinstance(message, TeacherCost):
            await self._book(message)
        elif isinstance(message, CheckpointSaved):
            self._pending = message
            self._on_disk.append(message.path)
            if self._uploader is None or self._uploader.done():
                self._uploader = asyncio.create_task(self._upload_checkpoints())
        else:
            self._tracking.log(message.metrics, step=message.step, time=self._clock())

    async def _book(self, cost: TeacherCost) -> None:
        """Book ``cost`` in the run's ledger as ``<stage>.<attempt>.teacher.<n>``. A failed write
        is logged and the stage runs on: the money is spent either way, and the stage keeps to
        its own budget from what it was told."""
        self._teacher_costs += 1
        name = f"{self._tags.stage}.{self._tags.attempt_id}.teacher.{self._teacher_costs:06d}"
        entry = LedgerEntry(
            time=self._clock(),
            stage=self._tags.stage,
            attempt_id=self._tags.attempt_id,
            category=CostCategory.TEACHER,
            amount_usd=cost.amount_usd,
            basis=CostBasis.MEASURED,
            source=cost.source,
        )
        try:
            await asyncio.to_thread(self._repo.ledger.append, name, entry)
        except Exception:
            _log.exception("booking the teacher cost %s as %s failed", cost.amount_usd, name)

    async def _upload_checkpoints(self) -> None:
        """Upload the newest reported checkpoint until none is pending. One reported while
        another uploads is skipped if a newer one comes before its turn. Once a checkpoint is
        uploaded, the directories of older ones are deleted. A failed upload, and a checkpoint no
        newer than the stored one, are logged and the stage runs on; its next checkpoint, or a
        new attempt, makes up for it."""
        while (saved := self._pending) is not None:
            self._pending = None
            try:
                recorded = await asyncio.to_thread(
                    self._checkpoints.save, self._tags.attempt_id, saved.step, saved.path
                )
            except StaleAttemptError:
                await self._give_up()
                return
            except Exception:
                _log.exception("uploading the checkpoint of step %s failed", saved.step)
                continue
            if not recorded:
                _log.warning("kept the stored checkpoint: step %s is no newer than it", saved.step)
                continue
            uploaded = self._on_disk.index(saved.path)
            older, self._on_disk = self._on_disk[:uploaded], self._on_disk[uploaded:]
            self._resume_from = saved.path
            await asyncio.to_thread(_remove, older)

    async def _begin_exit(self) -> None:
        """Pass the exit request to the running stage process, once per process, and kill the
        process if it has not exited ``exit_grace`` later. Without a process, the supervise
        loop sees the request before it starts one. A stage that already left ``running`` is
        not marked ``checkpointing``; its final transition records the outcome."""
        process = self._process
        if process is None or self._exit_sent:
            return
        self._exit_sent = True
        self._overdue_kill = asyncio.create_task(self._kill_when_overdue(process))
        await self._send(CommandName.CHECKPOINT_AND_EXIT)
        try:
            await self._move(StageStatus.CHECKPOINTING, expected={StageStatus.RUNNING})
        except StaleAttemptError:
            _log.debug("not marking checkpointing", exc_info=True)

    async def _kill_when_overdue(self, process: asyncio.subprocess.Process) -> None:
        await asyncio.sleep(self._settings.exit_grace.total_seconds())
        if process.returncode is None:
            _log.warning(
                "stage process did not exit within %s; killing it", self._settings.exit_grace
            )
            self._exit_overdue = True
            kill_session(process.pid)

    async def _send(self, command: CommandName) -> None:
        process = self._process
        if process is None or process.stdin is None or process.returncode is not None:
            return
        try:
            process.stdin.write(Command(command=command).model_dump_json().encode() + b"\n")
            await process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            _log.debug("stage process closed its stdin")

    async def _heartbeat(self) -> None:
        """Renew the lease and check the state every heartbeat. A store outage must not kill the
        stage, so a failed heartbeat is logged and the lease simply ages."""
        interval = self._settings.heartbeat_interval.total_seconds()
        while True:
            try:
                await asyncio.to_thread(
                    self._repo.write_lease, self._tags.stage, self._tags.attempt_id
                )
                state = await asyncio.to_thread(self._repo.state)
                if not await self._still_live(state):
                    return
                if state.stop_requested:
                    self.request_exit(StageStatus.STOPPED_USER)
            except Exception:
                _log.warning("heartbeat failed", exc_info=True)
            await asyncio.sleep(interval)

    async def _still_live(self, state: RunState) -> bool:
        """Whether this is still the stage's live attempt. If not, the stage process is killed
        at once, without a checkpoint, and the supervisor gives up."""
        if state.is_live_attempt(self._tags.stage, self._tags.attempt_id):
            return True
        await self._give_up()
        return False

    async def _give_up(self) -> None:
        """Stop for good: this attempt was superseded. The stage process is killed at once."""
        if not self._superseded:
            _log.warning("attempt %s was superseded; stopping", self._tags.attempt_id)
            self._superseded = True
        await self._kill_child()

    async def _kill_child(self) -> None:
        process = self._process
        if process is not None and process.returncode is None:
            kill_session(process.pid)
            await _exited(process)

    async def _fail(self, reason: str) -> StageStatus:
        _log.error("%s", reason)
        return await self._end(StageStatus.FAILED, reason=reason)

    async def _end(self, status: StageStatus, *, reason: str = "") -> StageStatus:
        await self._move(status, expected=ACTIVE_STATUSES, reason=reason)
        await self._tracking.end(status)
        return status

    async def _move(
        self, to: StageStatus, *, expected: Collection[StageStatus], reason: str = ""
    ) -> None:
        tags, now = self._tags, self._clock()
        await asyncio.to_thread(
            self._repo.update,
            lambda state: state.transition(
                tags.stage,
                attempt_id=tags.attempt_id,
                expected=expected,
                to=to,
                now=now,
                reason=reason,
            ),
        )


class _StderrTail:
    """The last lines a stage process wrote to stderr, each cut to ``STDERR_TAIL_WIDTH``
    characters. A carriage return ends a line too, so a progress bar leaves only its last
    frame."""

    def __init__(self) -> None:
        self._lines: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        self._partial = b""

    async def relay(self, stream: asyncio.StreamReader) -> None:
        """Copies ``stream`` to this process's stderr until it ends, keeping its tail."""
        while chunk := await stream.read(65536):
            await asyncio.to_thread(os.write, 2, chunk)
            self._feed(chunk)

    def _feed(self, chunk: bytes) -> None:
        *complete, partial = re.split(rb"[\r\n]", self._partial + chunk)
        self._partial = partial[: STDERR_TAIL_WIDTH * 4]
        self._lines.extend(line for line in map(_tail_line, complete) if line)

    def text(self) -> str:
        last = _tail_line(self._partial)
        return "\n".join([*self._lines, last] if last else self._lines)


async def _exited(process: asyncio.subprocess.Process) -> int:
    """Waits for ``process`` to exit and returns its exit code. ``Process.wait`` also waits for
    the process's pipes to close, which processes it started can hold open long after."""
    while (code := process.returncode) is None:
        await asyncio.sleep(_EXIT_POLL_SECONDS)
    return code


def _with_output(message: str, stderr_tail: str) -> str:
    """``message``, followed by the stage process's last output if it wrote any."""
    return f"{message}; its last output:\n{stderr_tail}" if stderr_tail else message


def _tail_line(line: bytes) -> str:
    return line.decode(errors="replace").rstrip()[:STDERR_TAIL_WIDTH]


def _remove(paths: Sequence[Path]) -> None:
    for path in paths:
        shutil.rmtree(path, ignore_errors=True)


def _empty_dir(path: Path) -> None:
    """Recreate ``path`` empty, so a crashed try's partial outputs never reach the cache."""
    _remove([path])
    path.mkdir(parents=True)
