"""What the CLI commands do, as core services (ADR-0022). The CLI only parses and prints."""

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from distillery.core.api.backend import Backend, NodeHandle
from distillery.core.api.clock import Clock, system_clock
from distillery.core.api.ids import RunId
from distillery.core.api.program import StagePrograms
from distillery.core.api.store import ArtifactStore
from distillery.core.planner import make_plan
from distillery.core.run.active import ActiveRuns
from distillery.core.run.ledger import total_usd
from distillery.core.run.orphans import terminate_orphans
from distillery.core.run.plan import NodeImageOf, Plan, StageGraph
from distillery.core.run.repository import RunRepository
from distillery.core.run.state import RunState


class AnotherRunActiveError(Exception):
    """v1 runs one run at a time (ADR-0022)."""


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
        programs: StagePrograms,
        clock: Clock = system_clock,
    ) -> None:
        self._store = store
        self._backend = backend
        self._programs = programs
        self._clock = clock
        self._active = ActiveRuns(store)

    def plan(self, graph: StageGraph, *, images: NodeImageOf) -> Plan:
        """Price ``graph`` with live offers under a new run id. Writes nothing."""
        run_id = RunId(f"{self._clock():%Y%m%d-%H%M%S}-{secrets.token_hex(2)}")
        return make_plan(
            graph,
            run_id=run_id,
            images=images,
            backend=self._backend,
            programs=self._programs,
            clock=self._clock,
        )

    def start(self, plan: Plan) -> None:
        """Create the run. The watcher starts its first stages."""
        self._refuse_other_active(plan.run_id)
        self._repo(plan.run_id).create(plan)

    def stop(self, run_id: RunId) -> None:
        """Ask the run to stop: running stages checkpoint and exit, nothing new starts."""
        self._repo(run_id).update(lambda s: s.model_copy(update={"stop_requested": True}))

    def resume(self, run_id: RunId) -> RunState:
        """Put every resumable stage back to ``pending`` and hand the run to the watcher again.

        Each resumed stage restarts from its latest checkpoint.
        """
        self._refuse_other_active(run_id)

        state = self._repo(run_id).update(RunState.resume)
        self._active.add(run_id)
        return state

    def view(self, run_id: RunId) -> RunView:
        return self._view(self._repo(run_id))

    def spent(self, run_id: RunId) -> Decimal:
        """What the run's ended attempts cost, from its ledger. Running attempts are not in it."""
        return total_usd(self._repo(run_id).ledger.read())

    def wait(
        self,
        run_id: RunId,
        *,
        poll: float,
        on_change: Callable[[RunView], None] = lambda _: None,
        on_poll: Callable[[RunView], None] = lambda _: None,
    ) -> RunView:
        """Poll the run until the watcher settles it, reporting every change of its state.

        ``on_poll`` sees the view of every poll that leaves the run going; ``selftest --local``
        drives its in-process watcher with it.
        """
        repo = self._repo(run_id)
        last: RunState | None = None
        while True:
            view = self._view(repo)
            if view.state != last:
                on_change(view)
                last = view.state
            if not view.active:
                return view
            on_poll(view)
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

    def _view(self, repo: RunRepository) -> RunView:
        return RunView(
            plan=repo.plan(), state=repo.state(), active=self._active.contains(repo.run_id)
        )

    def _repo(self, run_id: RunId) -> RunRepository:
        return RunRepository(self._store, run_id, clock=self._clock)
