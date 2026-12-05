"""Cost ledger entries (ADR-0011)."""

from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Final

from pydantic import Field

from distillery.core.api._model import ApiModel
from distillery.core.api.ids import AttemptId, StageName

_HOUR: Final = Decimal(3600)
_PRECISION: Final = Decimal("0.0001")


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


def cost_usd(price_per_hour: Decimal, duration: timedelta) -> Decimal:
    """What ``duration`` costs at ``price_per_hour``, to a hundredth of a cent."""
    hours = Decimal(duration.total_seconds()) / _HOUR
    return round_usd(price_per_hour * hours)


def round_usd(amount: Decimal) -> Decimal:
    return amount.quantize(_PRECISION, ROUND_HALF_UP)


def total_usd(entries: Iterable[LedgerEntry]) -> Decimal:
    """The sum of ``entries``. The live, unflushed spend of running attempts is not included."""
    return sum((e.amount_usd for e in entries), Decimal(0))
