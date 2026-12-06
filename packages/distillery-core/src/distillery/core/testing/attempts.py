"""A stage's attempts started and lost as the watcher does it, for tests that set up a state."""

from datetime import datetime

from distillery.core.api.ids import AttemptId, StageKey, StageName
from distillery.core.api.stage import StageStatus
from distillery.core.run.repository import RunRepository
from distillery.core.testing.samples import T0


def start_attempt(
    repo: RunRepository, stage: StageName, attempt: str, *, now: datetime = T0
) -> AttemptId:
    """Start attempt ``attempt`` of the ``pending`` stage and return its id."""
    attempt_id = AttemptId(attempt)
    repo.update(
        lambda s: s.start_attempt(stage, attempt_id=attempt_id, stage_key=StageKey("k"), now=now)
    )
    return attempt_id


def lose_attempt(
    repo: RunRepository, stage: StageName, attempt: str, *, now: datetime = T0
) -> None:
    """End attempt ``attempt`` as lost and put the stage back to ``pending``."""
    repo.update(
        lambda s: s.requeue_lost(
            stage, attempt_id=AttemptId(attempt), outcome=StageStatus.FAILED, now=now, reason="lost"
        )
    )
