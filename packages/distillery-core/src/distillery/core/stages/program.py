"""How the supervisor starts the process for a stage kind."""

from collections.abc import Mapping
from datetime import timedelta
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from distillery.core.api.stage import StageKind
from distillery.core.stages.noop import NoopProgram


class StageProgram(Protocol):
    @property
    def implementation_version(self) -> str:
        """The version of the stage's runtime: changes whenever the program's results could
        change, including when the engine or libraries it runs change. Part of the stage key,
        which leaves out the node image (ADR-0004)."""
        ...

    @property
    def params_model(self) -> type[BaseModel]:
        """Validates the stage's settings from the plan, and marks non-semantic ones."""
        ...

    def estimate_duration(self, params: BaseModel) -> timedelta:
        """How long the stage is expected to run with ``params``, without node start-up."""
        ...

    def command(self, context_file: Path) -> list[str]:
        """The command line that runs the stage with the given context file."""
        ...


type StagePrograms = Mapping[StageKind, StageProgram]
"""The program of each stage kind. Each process builds it once, at its entry point, and passes it
to everything that runs stages."""


class BuiltinProgram(StageProgram, Protocol):
    """A stage program of the core, which ``python -m distillery.core.stages KIND`` runs."""

    def main(self, argv: list[str]) -> int:
        """Run the stage in this process, from the arguments after the kind in ``command``, and
        return its exit code."""
        ...


def builtin_programs() -> Mapping[StageKind, BuiltinProgram]:
    """The stage programs built into the core."""
    return {StageKind.NOOP: NoopProgram()}
