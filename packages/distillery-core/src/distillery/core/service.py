"""What the CLI commands do, as core services (ADR-0022). The CLI only parses and prints."""

import secrets
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from distillery.core.api.backend import Backend, NodeHandle
from distillery.core.api.events import EventType, RunEvent
from distillery.core.api.ids import RunId
from distillery.core.api.stage import StageKind
from distillery.core.api.store import ArtifactStore
from distillery.core.clock import Clock, system_clock
from distillery.core.planner import PlannerSettings, make_plan
from distillery.core.run.active import ActiveRuns
from distillery.core.run.orphans import terminate_orphans
from distillery.core.run.plan import Plan, StageGraph
from distillery.core.run.repository import RunRepository
from distillery.core.run.state import RunState
from distillery.core.stages.program import StageProgram


class AnotherRunActiveError(Exception):
    """v1 runs one run at a time (ADR-0022)."""


class NothingToResumeError(Exception):
    """The run has no stopped, stalled or preempted stage and no stop request."""


@dataclass(frozen=True, slots=True)
class RunView:
    plan: Plan
    state: RunState
    active: bool


class RunService:
    def __init__(
        self,
        store: ArtifactStore,
        backend: Backend,
        *,
        programs: Mapping[StageKind, StageProgram] | None = None,
        planner: PlannerSettings | None = None,
        clock: Clock = system_clock,
    ) -> None:
        self._store = store
        self._backend = backend
        self._programs = programs
        self._planner = planner
        self._clock = clock
        self._active = ActiveRuns(store)

    def plan(self, graph: StageGraph, *, image: str) -> Plan:
        """Price ``graph`` with live offers under a new run id. Writes nothing."""
        run_id = RunId(f"{self._clock():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}")
        return make_plan(
            graph,
            run_id=run_id,
            image=image,
            backend=self._backend,
            programs=self._programs,
            settings=self._planner,
            clock=self._clock,
        )

    def start(self, plan: Plan) -> None:
        """Create the run. The watcher starts its first stages."""
        self._refuse_other_active(plan.run_id)
        repo = self._repo(plan.run_id)
        repo.create(plan)
        repo.events.append(
            RunEvent(time=self._clock(), type=EventType.RUN_STARTED, run_id=plan.run_id)
        )

    def stop(self, run_id: RunId) -> None:
        """Ask the run to stop: running stages checkpoint and exit, nothing new starts."""
        self._repo(run_id).update(lambda s: s.model_copy(update={"stop_requested": True}))

    def resume(self, run_id: RunId) -> RunState:
        """Put every resumable stage back to ``pending`` and hand the run to the watcher again.

        Each resumed stage restarts from its latest checkpoint.
        """
        self._refuse_other_active(run_id)

        def reopen(state: RunState) -> RunState:
            resumable = [n for n, s in state.stages.items() if s.status.is_resumable]
            if not resumable and not state.stop_requested:
                raise NothingToResumeError(run_id)
            for name in resumable:
                state = state.reopen(name)
            return state.model_copy(update={"stop_requested": False})

        state = self._repo(run_id).update(reopen)
        self._active.add(run_id)
        return state

    def view(self, run_id: RunId) -> RunView:
        repo = self._repo(run_id)
        return RunView(plan=repo.plan(), state=repo.state(), active=run_id in self._active.list())

    def wait(
        self,
        run_id: RunId,
        *,
        poll: float = 5,
        on_change: Callable[[RunView], None] = lambda _: None,
    ) -> RunView:
        """Poll the run until the watcher settles it, reporting every change of its state."""
        last: RunState | None = None
        while True:
            view = self.view(run_id)
            if view.state != last:
                on_change(view)
                last = view.state
            if not view.active:
                return view
            time.sleep(poll)

    def active_run(self) -> RunId | None:
        active = self._active.list()
        return active[0] if active else None

    def gc(self) -> list[NodeHandle]:
        """Terminate every node that no live attempt owns."""
        return terminate_orphans(self._store, self._backend)

    def _refuse_other_active(self, run_id: RunId) -> None:
        others = [r for r in self._active.list() if r != run_id]
        if others:
            raise AnotherRunActiveError(f"run {others[0]} is still active")

    def _repo(self, run_id: RunId) -> RunRepository:
        return RunRepository(self._store, run_id, clock=self._clock)
