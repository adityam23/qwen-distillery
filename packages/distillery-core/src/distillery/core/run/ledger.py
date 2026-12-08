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
    """What a cost paid for. Storage costs come with the work that books them."""

    COMPUTE = "compute"
    TEACHER = "teacher"
    """Teacher completions, as the stage that requested them reports their cost."""


class CostBasis(StrEnum):
    """How a figure was arrived at."""

    ESTIMATED = "estimated"
    MEASURED = "measured"
    """What the provider reported charging."""


class LedgerEntry(ApiModel):
    """One cost entry in ``runs/<run_id>/ledger/``."""

    time: datetime
    stage: StageName
    attempt_id: AttemptId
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
