"""Sample offers and stage graphs shaped like what the real backend and planner see.

Every test that needs an offer or a pipeline builds it here, so a change to what a real backend
offers is made once.
"""

from decimal import Decimal
from typing import Final

from pydantic import JsonValue

from distillery.core.api.backend import Offer, ResourceRequirement
from distillery.core.api.ids import StageName
from distillery.core.api.stage import StageKind
from distillery.core.run.plan import StageGraph, StageSpec

FIRST: Final = StageName("first")
SECOND: Final = StageName("second")
ONE_GPU: Final = ResourceRequirement(gpu_count=1)


def gpu_offer(
    offer_id: str = "gpu",
    price: str = "0.10",
    *,
    gpu_type: str = "FAKE",
    gpu_count: int = 1,
    gpu_memory_gb: int = 24,
    backend: str = "fake",
) -> Offer:
    """An on-demand GPU offer, the only kind Runpod makes."""
    return Offer(
        backend=backend,
        offer_id=offer_id,
        gpu_type=gpu_type,
        gpu_count=gpu_count,
        gpu_memory_gb=gpu_memory_gb,
        price_per_hour=Decimal(price),
        interruptible=False,
    )


def noop_graph(
    first: dict[str, JsonValue] | None = None, second: dict[str, JsonValue] | None = None
) -> StageGraph:
    """``FIRST`` then ``SECOND``, two noop stages on one GPU each, with the given params."""
    return StageGraph(
        stages=(
            StageSpec(name=FIRST, kind=StageKind.NOOP, params=first or {}, resources=ONE_GPU),
            StageSpec(
                name=SECOND,
                kind=StageKind.NOOP,
                params=second or {},
                needs=(FIRST,),
                resources=ONE_GPU,
            ),
        )
    )
