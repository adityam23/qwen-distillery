"""The ``train_sft`` stage program, which the planner and the supervisor use (ADR-0038).

It imports neither Axolotl nor transformers, so the CLI and the watcher can plan a stage
without them. The stage process runs ``distillery.engines.axolotl.runtime`` in the engine
image.
"""

from datetime import timedelta
from pathlib import Path
from typing import Final

from pydantic import BaseModel

from distillery.core.api import params_as, python_module_command
from distillery.engines.axolotl.params import TrainSftParams

AXOLOTL_VERSION: Final = "0.21.1"
"""The Axolotl release the engine image must hold. The stage process refuses to train with any
other, since the stage key does not include the node image."""

_REVISION: Final = "1"
"""The revision of this package's own translation and control of Axolotl."""

_RUNTIME_MODULE: Final = "distillery.engines.axolotl.runtime"


class AxolotlSftProgram:
    @property
    def implementation_version(self) -> str:
        return f"{_REVISION}+axolotl-{AXOLOTL_VERSION}"

    @property
    def params_model(self) -> type[BaseModel]:
        return TrainSftParams

    def estimate_duration(self, params: BaseModel) -> timedelta:
        sft = params_as(params, TrainSftParams)
        examples = sft.max_examples * sft.num_epochs
        return sft.estimated_startup + examples * timedelta(
            seconds=sft.estimated_seconds_per_example
        )

    def command(self, context_file: Path) -> list[str]:
        return python_module_command(_RUNTIME_MODULE, context_file)


PROGRAM: Final = AxolotlSftProgram()
"""What the ``train_sft`` entry point names."""
