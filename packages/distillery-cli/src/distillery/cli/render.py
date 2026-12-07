"""Plain-text tables for plans and run status."""

from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal

from distillery.core.api.backend import Offer
from distillery.core.run.plan import Plan
from distillery.core.service import RunView


def plan_table(plan: Plan) -> str:
    rows = [("stage", "node", "$/h", "cap $/h", "est. time", "est. cost")]
    for spec in plan.graph.stages:
        placement = plan.placements[spec.name]
        rows.append(
            (
                spec.name,
                _node(placement.offer),
                usd(placement.offer.price_per_hour),
                usd(placement.max_price_per_hour),
                _duration(placement.estimated_duration),
                usd(placement.estimated_cost_usd),
            )
        )
    rows.append(("total", "", "", "", "", usd(plan.estimated_cost_usd)))
    return f"run {plan.run_id}, {_images(plan)}\n{_table(rows)}"


def _images(plan: Plan) -> str:
    """Each node image of ``plan`` and the stages that run it, in stage order."""
    stages: dict[str, list[str]] = {}
    for spec in plan.graph.stages:
        stages.setdefault(plan.placements[spec.name].image, []).append(spec.name)
    return "; ".join(f"image {image} for {', '.join(names)}" for image, names in stages.items())


def status_table(view: RunView) -> str:
    """The status of each stage of the run, followed by why each stage that says why is in its
    status, its lines after the first indented."""
    rows = [("stage", "status", "attempts", "node")]
    reasons: list[str] = []
    for spec in view.plan.graph.stages:
        stage = view.state.stage(spec.name)
        attempt = stage.current_attempt
        node = (
            attempt.node.handle.node_id if attempt is not None and attempt.node is not None else ""
        )
        rows.append((spec.name, stage.status.value, str(len(stage.attempts)), node))
        if stage.reason:
            reasons.append(f"{spec.name}: " + stage.reason.replace("\n", "\n  "))
    activity = "active" if view.active else "settled"
    stopping = ", stop requested" if view.state.stop_requested else ""
    table = f"run {view.plan.run_id} ({activity}{stopping})\n{_table(rows)}"
    return "\n\n".join([table, *reasons])


def _node(offer: Offer) -> str:
    kind = "spot" if offer.interruptible else "on-demand"
    if offer.gpu_type is None or offer.gpu_count == 0:
        return f"cpu {kind}"
    return f"{offer.gpu_count}x {offer.gpu_type} {kind}"


def usd(amount: Decimal) -> str:
    return f"${amount:.2f}"


def _duration(duration: timedelta) -> str:
    minutes = round(duration.total_seconds() / 60)
    return f"{minutes // 60}h{minutes % 60:02d}m"


def _table(rows: Sequence[Sequence[str]]) -> str:
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = (
        "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True))
        for row in rows
    )
    return "\n".join(line.rstrip() for line in lines)
