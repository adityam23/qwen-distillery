"""The stage supervisor: the one long-lived platform process on a stage node (ADR-0010, ADR-0032).

It claims its attempt, keeps the heartbeat lease fresh, downloads inputs and the latest
checkpoint, runs the stage program as a child process, uploads checkpoints in the background as
the child reports them, so no upload holds the child up, sends its metrics to the tracker if
there is one (ADR-0018), books the teacher costs the child reports in the run's ledger and
uploads what the node logs every heartbeat, and commits the outputs, with the input files the
child carried (ADR-0066). It downloads no input file the stage's ``StageInputs.unread`` matches.
Store, backend and tracker calls are synchronous (ADR-0005) and run in threads so the heartbeat
never waits on them.

``SIGTERM``, which the backend sends ahead of the node's deadline, asks the stage to checkpoint
and exit; the attempt then ends ``preempted`` and the stage goes back to ``pending`` to continue
from that checkpoint, or ends ``failed`` if it saved none (ADR-0066). A stage that exits with
``EXIT_QUOTA_SPENT`` has checkpointed because a teacher's quota is spent; the attempt ends
``stopped:quota``, for the user to resume once it resets (ADR-0069).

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
import signal
import tempfile
import threading
from collections import deque
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from pydantic import ValidationError

from distillery.core.api.backend import NodeTags
from distillery.core.api.clock import Clock, system_clock
from distillery.core.api.execution import kill_session
from distillery.core.api.ids import AttemptId, RunId, StageName
from distillery.core.api.program import (
    EXIT_QUOTA_SPENT,
    Carried,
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
from distillery.core.logs import LOG_FORMAT, log_to_stderr
from distillery.core.plugins import load_programs
from distillery.core.run.artifacts import (
    ArtifactCache,
    ArtifactManifest,
    InputMissingError,
    carried_files,
)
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
QUOTA_SPENT = "a teacher's quota is spent: resume the run once it resets"
"""Why an attempt whose stage exited with ``EXIT_QUOTA_SPENT`` ended ``stopped:quota``."""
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
    killed. Shorter than ``NODE_STOP_GRACE``, so a stage asked to stop ahead of its node's
    deadline has its checkpoint uploaded before the node is killed."""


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
    log_to_stderr()
    tags = NodeTags(
        run_id=RunId(args.run), stage=StageName(args.stage), attempt_id=AttemptId(args.attempt)
    )
    try:
        status = asyncio.run(_supervise_this_node(tags, args.workdir / tags.attempt_id))
    except ConfigError as error:
        _log.error("%s", error)
        return 1
    except StaleAttemptError as error:
        _log.error("this attempt is no longer the stage's current one: %s", error)
        return 1
    _log.info("%s/%s ended %s", tags.run_id, tags.stage, status)
    return 0


async def _supervise_this_node(tags: NodeTags, workdir: Path) -> StageStatus:
    """``run_node`` as the node's own process runs it: ``SIGTERM`` asks the stage to stop, and
    what the process logs is uploaded with the stage's output."""
    supervisor = node_supervisor(tags, workdir, os.environ, programs=load_programs())
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, supervisor.request_exit, StageStatus.PREEMPTED)
    logging.getLogger().addHandler(supervisor.log_handler)
    return await supervisor.run()


def node_supervisor(
    tags: NodeTags,
    workdir: Path,
    environ: Mapping[str, str],
    *,
    programs: StagePrograms,
    settings: SupervisorSettings | None = None,
    clock: Clock = system_clock,
) -> "Supervisor":
    """The supervisor of the attempt ``tags`` names, against the store and tracker the watcher
    put in ``environ``. Raises ``ConfigError`` if ``environ`` names no usable store."""
    return Supervisor(
        store_from_env(environ),
        tags,
        workdir,
        programs=programs,
        settings=settings,
        tracker=tracker_from_env(environ),
        clock=clock,
    )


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
    supervisor = node_supervisor(
        tags, workdir, environ, programs=programs, settings=settings, clock=clock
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
        self._unbooked: dict[str, Decimal] = {}
        """What the stage reported its teacher completions cost since the last booking, by
        source."""
        self._carried: list[Path] = []
        """The input files the current try of the stage process reported ``Carried``."""
        self._bookings: list[tuple[str, LedgerEntry]] = []
        """Ledger entries made from reported costs and not yet written, with their names."""
        self._booked = 0
        """How many teacher cost entries this attempt made, which names the next."""
        self._log = _NodeLog()
        self.log_handler: logging.Handler = _NodeLogHandler(self._log)
        """Adds what a logger logs to what the node's log uploads, for the process that runs
        this supervisor to attach."""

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
            await self._book_teacher_costs()
            await self._upload_log()
            await self._tracking.close()

    def request_exit(self, reason: StageStatus) -> None:
        """Ask the stage to checkpoint and exit, ending the attempt as ``reason``. A stage
        process that has not exited ``exit_grace`` after the request is killed.

        Used for a user stop and for ``SIGTERM`` (``preempted``), and later for budget and
        degradation exits. Must be called from the supervisor's event loop. Only the first
        request counts.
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
        program = self._programs[spec.kind]
        inputs = await asyncio.to_thread(self._download_inputs, manifests, program.inputs.unread)
        resume_dir = self._workdir / "resume"
        if await asyncio.to_thread(self._checkpoints.download_latest, resume_dir) is not None:
            self._resume_from = resume_dir
            self._on_disk.append(resume_dir)
        await self._move(StageStatus.RUNNING, expected={StageStatus.BOOTSTRAPPING})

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
            if self._superseded or (self._exit_reason is not None and code != 0):
                break
            if code == 0:
                await self._move(
                    StageStatus.FINALIZING,
                    expected={StageStatus.RUNNING, StageStatus.CHECKPOINTING},
                )
                try:
                    await asyncio.to_thread(
                        self._cache.commit,
                        stage_key,
                        context.output_dir,
                        kind=spec.kind,
                        inputs=manifests,
                        run_id=self._tags.run_id,
                        stage=spec.name,
                        carried=carried_files(self._carried, inputs, manifests),
                    )
                except ValueError as error:
                    return await self._fail(f"cannot commit the outputs of {spec.name}: {error}")
                return await self._end(StageStatus.SUCCEEDED)
            if code == EXIT_QUOTA_SPENT:
                return await self._end(StageStatus.STOPPED_QUOTA, reason=QUOTA_SPENT)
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
        if self._exit_reason is StageStatus.PREEMPTED:
            return await self._hand_back(reason)
        return await self._end(self._exit_reason, reason=reason)

    async def _hand_back(self, reason: str) -> StageStatus:
        """End the attempt of a node asked to stop as ``preempted`` and put the stage back to
        ``pending``, to continue from the checkpoint the attempt saved; or, if it saved none,
        end it ``failed``, since another attempt would only stop at the same point."""
        stopped = "the node was asked to stop"
        state = await asyncio.to_thread(self._repo.state)
        checkpoint = state.stage(self._tags.stage).checkpoint
        if checkpoint is None or checkpoint.attempt_id != self._tags.attempt_id:
            return await self._fail(
                f"{stopped} before the stage saved a checkpoint: give the stage a longer "
                "estimated_duration, or have it checkpoint sooner"
            )
        tags, now = self._tags, self._clock()
        await asyncio.to_thread(
            self._repo.update,
            lambda s: s.requeue(
                tags.stage,
                attempt_id=tags.attempt_id,
                outcome=StageStatus.PREEMPTED,
                now=now,
                reason=f"{stopped}; {reason}" if reason else stopped,
            ),
        )
        await self._tracking.end(StageStatus.PREEMPTED)
        return StageStatus.PREEMPTED

    def _download_inputs(
        self, manifests: Mapping[StageName, ArtifactManifest], unread: Collection[str]
    ) -> dict[str, Path]:
        inputs: dict[str, Path] = {}
        for need, manifest in manifests.items():
            inputs[need] = self._workdir / "inputs" / need
            self._cache.download(manifest, inputs[need], unread)
        return inputs

    async def _run_child(self, program: StageProgram, context: StageContext) -> tuple[int, str]:
        """Runs the stage process to its end, handling its reports as they come, then kills what
        is left of its session. Returns its exit code and the tail of what it wrote to stderr,
        which is relayed to this process's stderr as it comes. A process it started that left
        its session and keeps its output open holds this up."""
        context_file = self._workdir / "context.json"
        context_file.parent.mkdir(parents=True, exist_ok=True)
        context_file.write_text(context.model_dump_json())
        self._carried = []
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
            asyncio.create_task(stderr.relay(process.stderr, self._log)),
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
            self._unbooked[message.source] = (
                self._unbooked.get(message.source, Decimal()) + message.amount_usd
            )
        elif isinstance(message, Carried):
            self._carried.extend(message.paths)
        elif isinstance(message, CheckpointSaved):
            self._pending = message
            self._on_disk.append(message.path)
            if self._uploader is None or self._uploader.done():
                self._uploader = asyncio.create_task(self._upload_checkpoints())
        else:
            self._tracking.log(message.metrics, step=message.step, time=self._clock())

    async def _book_teacher_costs(self) -> None:
        """Book what the stage reported its teacher completions cost since the last booking,
        one ledger entry per source, each named ``<stage>.<attempt>.teacher.<n>``. An entry
        whose write fails is written again under its name at the next booking, so it is never
        booked twice; the stage runs on either way, keeping to its own budget from what it was
        told."""
        costs, self._unbooked = self._unbooked, {}
        for source, amount in sorted(costs.items()):
            self._booked += 1
            name = f"{self._tags.stage}.{self._tags.attempt_id}.teacher.{self._booked:06d}"
            entry = LedgerEntry(
                time=self._clock(),
                stage=self._tags.stage,
                attempt_id=self._tags.attempt_id,
                category=CostCategory.TEACHER,
                amount_usd=amount,
                basis=CostBasis.MEASURED,
                source=source,
            )
            self._bookings.append((name, entry))
        for name, entry in list(self._bookings):
            try:
                await asyncio.to_thread(self._repo.ledger.append, name, entry)
            except Exception:
                _log.warning("booking the teacher cost %s failed", name, exc_info=True)
                continue
            self._bookings.remove((name, entry))

    async def _upload_log(self) -> None:
        """Upload what the node logged since the last upload as the attempt's next log
        segment. A failed upload is logged and its text uploaded with the next segment."""
        text = self._log.take()
        if not text:
            return
        number = self._log.segments + 1
        try:
            await asyncio.to_thread(
                self._repo.write_log, self._tags.stage, self._tags.attempt_id, number, text
            )
        except Exception:
            self._log.put_back(text)
            _log.warning("uploading log segment %s failed", number, exc_info=True)
            return
        self._log.segments = number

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
                await self._book_teacher_costs()
                await self._upload_log()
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

    async def relay(self, stream: asyncio.StreamReader, log: "_NodeLog") -> None:
        """Copies ``stream`` to this process's stderr and to ``log`` until it ends, keeping its
        tail."""
        while chunk := await stream.read(65536):
            await asyncio.to_thread(os.write, 2, chunk)
            log.write(chunk)
            self._feed(chunk)

    def _feed(self, chunk: bytes) -> None:
        *complete, partial = re.split(rb"[\r\n]", self._partial + chunk)
        self._partial = partial[: STDERR_TAIL_WIDTH * 4]
        self._lines.extend(line for line in map(_tail_line, complete) if line)

    def text(self) -> str:
        last = _tail_line(self._partial)
        return "\n".join([*self._lines, last] if last else self._lines)


class _NodeLog:
    """What the node logged since the last upload: the supervisor's records and the stage
    process's stderr, in the order they came. Written from any thread."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._chunks: list[bytes] = []
        self.segments = 0
        """How many segments were uploaded, which numbers the next."""

    def write(self, chunk: bytes) -> None:
        with self._lock:
            self._chunks.append(chunk)

    def take(self) -> bytes:
        """Everything written since the last ``take``, which is then forgotten."""
        with self._lock:
            text, self._chunks = b"".join(self._chunks), []
        return text

    def put_back(self, text: bytes) -> None:
        """Return ``text``, taken but not uploaded, ahead of what was written since."""
        with self._lock:
            self._chunks.insert(0, text)


class _NodeLogHandler(logging.Handler):
    def __init__(self, log: _NodeLog) -> None:
        super().__init__()
        self._log = log
        self.setFormatter(logging.Formatter(LOG_FORMAT))

    def emit(self, record: logging.LogRecord) -> None:
        self._log.write(f"{self.format(record)}\n".encode(errors="replace"))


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
