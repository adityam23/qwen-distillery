"""Cost ledger entries (ADR-0011)."""

from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from pydantic import Field

from distillery.core.api._model import ApiModel
from distillery.core.api.ids import AttemptId, StageName


class CostCategory(StrEnum):
    COMPUTE = "compute"
    TEACHER_API = "teacher_api"
    STORAGE = "storage"
    OTHER = "other"


class CostBasis(StrEnum):
    MEASURED = "measured"
    ESTIMATED = "estimated"


class LedgerEntry(ApiModel):
    """One cost entry in ``runs/<run_id>/ledger/``."""

    time: datetime
    stage: StageName | None
    """``None`` for costs of the run as a whole."""
    attempt_id: AttemptId | None
    category: CostCategory
    amount_usd: Decimal = Field(ge=0)
    basis: CostBasis
    source: str
    """What the figure comes from, for example ``runpod billing`` or ``price x uptime``."""


def total_usd(entries: Iterable[LedgerEntry]) -> Decimal:
    """The sum of ``entries``. The live, unflushed spend of running attempts is not included."""
    return sum((e.amount_usd for e in entries), Decimal(0))
