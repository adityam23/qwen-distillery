from collections.abc import Callable

import pytest

from distillery.core.api import RunId, RunOutcome
from distillery.core.run import (
    ActiveRuns,
    AnotherRunActiveError,
    ClaimContendedError,
    Plan,
    RunClaim,
    RunRepository,
)
from distillery.core.run import claim as claim_module
from distillery.core.run.claim import CLAIM_TRIES, Claim
from distillery.core.run.documents import put_document
from distillery.core.run.layout import RUN_CLAIM
from distillery.core.testing import InMemoryStore

OTHER = RunId("r2")


def _create(store: InMemoryStore, plan: Plan, run_id: RunId | None = None) -> RunRepository:
    plan = plan if run_id is None else plan.model_copy(update={"run_id": run_id})
    repo = RunRepository(store, plan.run_id)
    repo.create(plan)
    return repo


def _settle(repo: RunRepository) -> None:
    repo.update(lambda s: s.model_copy(update={"stop_requested": True}).settle(RunOutcome.STOPPED))


def test_a_run_holds_the_claim_until_it_ends(plan: Plan) -> None:
    store = InMemoryStore()
    first = _create(store, plan)
    with pytest.raises(AnotherRunActiveError, match="r1"):
        RunClaim(store).check(OTHER)
    with pytest.raises(AnotherRunActiveError):
        _create(store, plan, OTHER)
    assert ActiveRuns(store).list() == [plan.run_id]

    _settle(first)
    RunClaim(store).check(OTHER)
    _create(store, plan, OTHER)
    with pytest.raises(AnotherRunActiveError, match="r2"):
        first.resume()
    assert first.state().generation == 0


def test_a_claim_taken_for_a_resume_outlives_the_settled_generation(plan: Plan) -> None:
    store = InMemoryStore()
    first = _create(store, plan)
    _settle(first)
    RunClaim(store).take(plan.run_id, first.state().resume().generation)
    with pytest.raises(AnotherRunActiveError):
        RunClaim(store).take(OTHER, 0)
    assert first.resume().generation == 1


def test_a_claim_of_a_run_that_is_gone_is_free(plan: Plan) -> None:
    store = InMemoryStore()
    RunClaim(store).take(RunId("gone"), 0)
    _create(store, plan)


def _racing(store: InMemoryStore, times: int) -> Callable[..., object]:
    raced = 0

    def put(*args: object, **kwargs: object) -> object:
        nonlocal raced
        if raced < times:
            raced += 1
            put_document(store, RUN_CLAIM, Claim(run_id=OTHER, generation=raced))
        return put_document(*args, **kwargs)  # pyright: ignore[reportArgumentType]

    return put


def test_of_two_runs_taking_the_claim_at_once_one_wins(
    plan: Plan, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = InMemoryStore()
    _create(store, plan, OTHER)
    _settle(RunRepository(store, OTHER))
    monkeypatch.setattr(claim_module, "put_document", _racing(store, 1))
    with pytest.raises(AnotherRunActiveError, match="r2"):
        RunClaim(store).take(plan.run_id, 0)


def _always(*_: object) -> bool:
    return True


def test_taking_a_claim_that_keeps_changing_gives_up(
    plan: Plan, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = InMemoryStore()
    monkeypatch.setattr(claim_module, "put_document", _racing(store, CLAIM_TRIES))
    monkeypatch.setattr(RunClaim, "_has_ended", _always)
    with pytest.raises(ClaimContendedError):
        RunClaim(store).take(plan.run_id, 0)
