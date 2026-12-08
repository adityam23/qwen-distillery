"""The run claim (``layout.RUN_CLAIM``): v1 lets one run spend at a time (ADR-0022, ADR-0047).

The claim names a run and the generation of its state it was taken for. It passes from run to
run only by conditional write, so of two runs taking it at once exactly one wins. It is never
released: it is free once the run it names has ended at that generation or a later one, which
the run's own state says. A settle of an earlier generation, read before a resume, therefore
never frees the claim the resume took.
"""

from pydantic import Field

from distillery.core.api._model import ApiModel
from distillery.core.api.ids import RunId
from distillery.core.api.store import (
    ArtifactStore,
    ETag,
    ObjectNotFoundError,
    PreconditionFailedError,
)
from distillery.core.run.documents import find_document, get_document, put_document
from distillery.core.run.layout import RUN_CLAIM, RunLayout
from distillery.core.run.state import RunState

CLAIM_TRIES = 5
"""How often ``take`` re-reads a claim that changed under it before it gives up."""


class AnotherRunActiveError(Exception):
    """Another run holds the claim and has not ended: v1 runs one run at a time (ADR-0022)."""


class ClaimContendedError(Exception):
    """The claim changed ``CLAIM_TRIES`` times while a run tried to take it."""


class Claim(ApiModel):
    """The run that may spend, and the generation of its state it took the claim for."""

    run_id: RunId
    generation: int = Field(ge=0)


class RunClaim:
    def __init__(self, store: ArtifactStore) -> None:
        self._store = store

    def check(self, run_id: RunId) -> None:
        """Raise ``AnotherRunActiveError`` if a run other than ``run_id`` holds the claim.

        Writes nothing, so a run can be refused before anything of it is written; only ``take``
        decides."""
        self._read_free_for(run_id)

    def take(self, run_id: RunId, generation: int) -> None:
        """Make ``run_id`` the run that may spend, for its state's ``generation``.

        Holding the claim for that generation or a later one already is enough. Raises
        ``AnotherRunActiveError`` if another run holds it and has not ended."""
        wanted = Claim(run_id=run_id, generation=generation)
        for _ in range(CLAIM_TRIES):
            held, etag = self._read_free_for(run_id)
            if held is not None and held.generation >= generation:
                return
            try:
                put_document(
                    self._store, RUN_CLAIM, wanted, if_match=etag, if_none_match=etag is None
                )
            except PreconditionFailedError:
                continue
            return
        raise ClaimContendedError(f"{RUN_CLAIM} changed {CLAIM_TRIES} times")

    def _read_free_for(self, run_id: RunId) -> tuple[Claim | None, ETag | None]:
        """The claim if ``run_id`` holds it, ``None`` if it is free, and its ETag.

        Raises ``AnotherRunActiveError`` if another run holds it and has not ended."""
        try:
            held, etag = get_document(self._store, RUN_CLAIM, Claim)
        except ObjectNotFoundError:
            return None, None
        if held.run_id == run_id:
            return held, etag
        if not self._has_ended(held):
            raise AnotherRunActiveError(f"run {held.run_id} is still active")
        return None, etag

    def _has_ended(self, claim: Claim) -> bool:
        state = find_document(self._store, RunLayout(claim.run_id).state, RunState)
        return state is None or (state.outcome is not None and state.generation >= claim.generation)
