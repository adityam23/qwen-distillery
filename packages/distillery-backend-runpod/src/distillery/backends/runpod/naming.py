"""Pod names: how a pod carries the run, stage and attempt it belongs to (ADR-0031).

Runpod's pod create takes no tags, so the name is the only place ours live:
``distillery.<run_id>.<stage>.<attempt_id>``. Run ids, stage names and attempt ids never contain
``.`` (``NAME_PATTERN``), so the name splits back unambiguously.
"""

import re
from typing import Final

from distillery.core.api import NAME_PATTERN, AttemptId, NodeTags, RunId, StageName

PREFIX: Final = "distillery"
_PART: Final = NAME_PATTERN.removeprefix("^").removesuffix("$")
_NAME: Final = re.compile(
    rf"^{PREFIX}\.(?P<run>{_PART})\.(?P<stage>{_PART})\.(?P<attempt>{_PART})$"
)


def pod_name(tags: NodeTags) -> str:
    return f"{PREFIX}.{tags.run_id}.{tags.stage}.{tags.attempt_id}"


def parse_pod_name(name: str) -> NodeTags | None:
    """The tags of a pod we named, or ``None`` for any other pod."""
    match = _NAME.match(name)
    if match is None:
        return None
    return NodeTags(
        run_id=RunId(match["run"]),
        stage=StageName(match["stage"]),
        attempt_id=AttemptId(match["attempt"]),
    )
