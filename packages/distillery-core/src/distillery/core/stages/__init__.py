"""Stage programs: the child processes a supervisor runs, and how it talks to them."""

from distillery.core.stages.noop import NoopParams, NoopProgram
from distillery.core.stages.program import StageProgram, StagePrograms, builtin_programs
from distillery.core.stages.protocol import (
    EXIT_RESUMABLE,
    CheckpointSaved,
    Command,
    CommandName,
    Progress,
    StageContext,
    StageMessage,
    parse_message,
)

__all__ = [
    "EXIT_RESUMABLE",
    "CheckpointSaved",
    "Command",
    "CommandName",
    "NoopParams",
    "NoopProgram",
    "Progress",
    "StageContext",
    "StageMessage",
    "StageProgram",
    "StagePrograms",
    "builtin_programs",
    "parse_message",
]
