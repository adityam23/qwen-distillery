"""Orphan nodes: tagged nodes that no live attempt owns (ADR-0027, ADR-0031)."""

from distillery.core.api.backend import Backend, NodeHandle
from distillery.core.api.ids import RunId
from distillery.core.api.store import ArtifactStore
from distillery.core.run.repository import RunNotFoundError, RunRepository
from distillery.core.run.state import RunState


def find_orphans(store: ArtifactStore, backend: Backend) -> list[NodeHandle]:
    """Nodes that no attempt holds: their attempt is unknown, ended before its node was
    recorded, released its node, or runs on a different node.

    Nodes are listed before any state is read. Because an attempt is written to ``state.json``
    before its node is provisioned, a node that is being started is never taken for an orphan.
    The node of an ended attempt stays its attempt's until the watcher releases it, so the
    sweep never races the watcher's release, which also books the node's cost.
    """
    nodes = backend.nodes()
    states: dict[RunId, RunState | None] = {}
    orphans: list[NodeHandle] = []
    for node in nodes:
        run_id = node.tags.run_id
        if run_id not in states:
            states[run_id] = _state_or_none(store, run_id)
        if not _is_owned(node, states[run_id]):
            orphans.append(node)
    return orphans


def terminate_orphans(store: ArtifactStore, backend: Backend) -> list[NodeHandle]:
    """Terminate every orphan node and return the ones terminated."""
    orphans = find_orphans(store, backend)
    for node in orphans:
        backend.terminate(node)
    return orphans


def _state_or_none(store: ArtifactStore, run_id: RunId) -> RunState | None:
    try:
        return RunRepository(store, run_id).state()
    except RunNotFoundError:
        return None


def _is_owned(node: NodeHandle, state: RunState | None) -> bool:
    """Whether an attempt of the run holds ``node``, or is still being provisioned and so has
    not recorded its node yet."""
    if state is None or node.tags.stage not in state.stages:
        return False
    for attempt in state.stages[node.tags.stage].attempts:
        if attempt.attempt_id != node.tags.attempt_id:
            continue
        if attempt.node is None:
            return attempt.ended is None
        held = attempt.held_node
        return held is not None and held.handle.node_id == node.node_id
    return False
