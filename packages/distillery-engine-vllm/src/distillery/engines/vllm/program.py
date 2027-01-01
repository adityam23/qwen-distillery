"""The ``eval`` stage program, which the planner and the supervisor use (ADR-0044, ADR-0060).

It imports neither vLLM nor torch, so the CLI and the watcher can plan a stage without them.
The stage process runs ``distillery.engines.vllm.runtime`` in the engine image.
"""

from collections.abc import Sequence
from typing import Final, cast

from distillery.core.api import (
    DomainPack,
    PluginGroup,
    StageInputs,
    StageKind,
    fixed_duration_program,
    load_plugin,
)
from distillery.engines.vllm.params import EvalParams

VLLM_VERSION: Final = "0.32.0"
"""The vLLM release the engine image must hold: the last one published for CUDA 12."""

_REVISION: Final = "1"
"""The revision of this package's own merge, generation and scoring."""


def check_suite(params: EvalParams, _inputs: Sequence[StageKind]) -> None:
    """Raises ``ValueError`` unless the domain names the suite. The planner checks this before
    the run spends anything, with the domain plugin built from its settings as the plan holds
    them, no secret resolved."""
    domain = cast(
        DomainPack,
        load_plugin(PluginGroup.DOMAINS, params.domain.kind).build(params.domain.settings),
    )
    if params.suite not in (names := domain.suite_names()):
        raise ValueError(f"the domain has no eval suite {params.suite!r} (it has {list(names)})")


PROGRAM: Final = fixed_duration_program(
    "distillery.engines.vllm.runtime",
    f"{_REVISION}+vllm-{VLLM_VERSION}",
    EvalParams,
    StageInputs(frozenset({StageKind.TRAIN_SFT}), most=1),
    check_suite,
)
"""What the ``eval`` entry point names."""
