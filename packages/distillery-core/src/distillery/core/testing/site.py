"""A whole deployment in one process: a store, a backend whose nodes run here, and a watcher."""

from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from distillery.core.api.clock import Clock, system_clock
from distillery.core.node import NodeEnvironment
from distillery.core.notify import FilteredNotifier
from distillery.core.stages.program import builtin_programs
from distillery.core.supervisor import SupervisorSettings
from distillery.core.testing.backend import FakeBackend
from distillery.core.testing.launcher import InProcessLauncher
from distillery.core.testing.plugins import node_environment
from distillery.core.testing.store import InMemoryStore
from distillery.core.testing.tracker import RecordingTracker
from distillery.core.watch import RunWatcher, WatcherSettings


class InProcessSite:
    """An in-memory store, a fake backend whose nodes run their supervisors in threads of this
    process, and a watcher over both, all on the built-in stage programs.

    The backend has no offers until the caller adds them. Nodes find the store and ``tracker``
    as real nodes do, unless ``nodes_run`` is false, in which case provisioned nodes never start,
    or ``environment`` replaces what the watcher gives them.
    """

    def __init__(
        self,
        workdir: Path,
        *,
        settings: WatcherSettings | None = None,
        heartbeat: timedelta = timedelta(milliseconds=20),
        clock: Clock = system_clock,
        tracker: RecordingTracker | None = None,
        notifiers: Sequence[FilteredNotifier] = (),
        nodes_run: bool = True,
        environment: NodeEnvironment | None = None,
    ) -> None:
        self.programs = builtin_programs()
        self.store = InMemoryStore(clock)
        self.launcher = InProcessLauncher(
            workdir,
            programs=self.programs,
            settings=SupervisorSettings(heartbeat_interval=heartbeat),
        )
        self.backend = FakeBackend(launcher=self.launcher if nodes_run else None)
        self.watcher = RunWatcher(
            self.store,
            self.backend,
            settings,
            node_environment=environment or node_environment(self.store, tracker),
            notifiers=notifiers,
            tracker=tracker,
            programs=self.programs,
            clock=clock,
        )

    def close(self) -> None:
        """Terminate every node still up, which stops its supervisor."""
        for node in self.backend.nodes():
            self.backend.terminate(node)
