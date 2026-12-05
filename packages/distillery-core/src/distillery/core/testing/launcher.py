"""Runs node workloads in the test process: each node's supervisor in its own thread."""

import asyncio
import contextlib
import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from distillery.core.api.backend import NodeHandle, NodeLaunch
from distillery.core.api.stage import StageKind, StageStatus
from distillery.core.api.store import ArtifactStore
from distillery.core.clock import Clock, system_clock
from distillery.core.stages.program import StageProgram
from distillery.core.supervisor import Supervisor, SupervisorSettings


@dataclass
class _Node:
    thread: threading.Thread | None = None
    loop: asyncio.AbstractEventLoop | None = None
    task: asyncio.Task[StageStatus] | None = None
    started: threading.Event = field(default_factory=threading.Event)
    result: StageStatus | BaseException | None = None


class InProcessLauncher:
    """A ``NodeLauncher`` that runs the supervisor of each node in a thread of this process.

    The supervisor gets the store object directly. Stopping a node cancels its supervisor at
    once, which kills the stage process: a preemption without warning.
    """

    def __init__(
        self,
        store: ArtifactStore,
        workdir: Path,
        *,
        programs: Mapping[StageKind, StageProgram] | None = None,
        settings: SupervisorSettings | None = None,
        clock: Clock = system_clock,
    ) -> None:
        self._store = store
        self._workdir = workdir
        self._programs = programs
        self._settings = settings
        self._clock = clock
        self._nodes: dict[str, _Node] = {}
        self._lock = threading.Lock()

    def start(self, node: NodeHandle, launch: NodeLaunch) -> None:
        state = _Node()
        supervisor = Supervisor(
            self._store,
            launch.tags,
            self._workdir / node.node_id,
            programs=self._programs,
            settings=self._settings,
            clock=self._clock,
        )
        state.thread = threading.Thread(
            target=self._run, args=(state, supervisor), name=node.node_id, daemon=True
        )
        with self._lock:
            self._nodes[node.node_id] = state
        state.thread.start()

    def stop(self, node: NodeHandle) -> None:
        state = self._node(node)
        state.started.wait()
        if state.loop is not None and state.task is not None:
            # The supervisor may already have ended and closed its loop.
            with contextlib.suppress(RuntimeError):
                state.loop.call_soon_threadsafe(state.task.cancel)
        assert state.thread is not None
        state.thread.join()

    def wait(self, node: NodeHandle, timeout: float = 30) -> StageStatus | BaseException | None:
        """Wait for the node's supervisor to end and return its status or what it raised.

        Returns ``None`` if it is still running after ``timeout`` seconds.
        """
        state = self._node(node)
        assert state.thread is not None
        state.thread.join(timeout)
        return None if state.thread.is_alive() else state.result

    def _node(self, node: NodeHandle) -> _Node:
        with self._lock:
            return self._nodes[node.node_id]

    @staticmethod
    def _run(state: _Node, supervisor: Supervisor) -> None:
        async def main() -> StageStatus:
            state.loop = asyncio.get_running_loop()
            task = asyncio.current_task()
            assert task is not None
            state.task = task
            state.started.set()
            return await supervisor.run()

        try:
            state.result = asyncio.run(main())
        except BaseException as error:  # reported to the test through wait()
            state.result = error
        finally:
            state.started.set()
