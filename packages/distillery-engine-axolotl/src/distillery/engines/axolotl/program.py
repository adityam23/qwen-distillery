"""The ``train_sft`` stage program, which the planner and the supervisor use (ADR-0038).

It imports neither Axolotl nor transformers, so the CLI and the watcher can plan a stage
without them. The stage process runs ``distillery.engines.axolotl.runtime`` in the engine
image.
"""

from datetime import timedelta
from typing import Final

from distillery.core.api import NO_INPUTS, ModuleProgram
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


PROGRAM: Final = ModuleProgram(
    module="distillery.engines.axolotl.runtime",
    implementation_version=f"{_REVISION}+axolotl-{AXOLOTL_VERSION}",
    params_model=TrainSftParams,
    estimate=_estimate,
    inputs=NO_INPUTS,
)
"""What the ``train_sft`` entry point names."""
