"""The ``train_sft`` stage program, which the planner and the supervisor use (ADR-0038).

It imports neither Axolotl nor transformers, so the CLI and the watcher can plan a stage
without them. The stage process runs ``distillery.engines.axolotl.runtime`` in the engine
image.
"""

from collections.abc import Sequence
from datetime import timedelta
from typing import Final

from distillery.core.api import ModuleProgram, StageInputs, StageKind
from distillery.engines.axolotl.params import TrainSftParams

AXOLOTL_VERSION: Final = "0.21.1"
"""The Axolotl release the engine image must hold. The stage process refuses to train with any
other, since the stage key does not include the node image."""

_REVISION: Final = "1"
"""The revision of this package's own translation and control of Axolotl."""


def _estimate(params: TrainSftParams) -> timedelta:
    examples = params.max_examples * params.num_epochs
    return params.estimated_startup + examples * timedelta(
        seconds=params.estimated_seconds_per_example
    )


def check_source(params: TrainSftParams, inputs: Sequence[StageKind]) -> None:
    """Raises ``ValueError`` unless the stage trains on exactly one source: the Hub dataset its
    params name, or the chats of the ``dataset`` stage it needs."""
    if inputs and params.dataset is not None:
        raise ValueError(
            f"trains on the chats of the {inputs[0]} stage it needs, so it takes no Hub dataset"
            f" (got {params.dataset})"
        )
    if not inputs and params.dataset is None:
        raise ValueError(
            "has nothing to train on: give a Hub dataset (dataset, dataset_revision and"
            " dataset_file) or a dataset stage it needs"
        )


PROGRAM: Final = ModuleProgram(
    module="distillery.engines.axolotl.runtime",
    implementation_version=f"{_REVISION}+axolotl-{AXOLOTL_VERSION}",
    params_model=TrainSftParams,
    estimate=_estimate,
    inputs=StageInputs(frozenset({StageKind.DATASET}), most=1),
    check_params=check_source,
)
"""What the ``train_sft`` entry point names."""
