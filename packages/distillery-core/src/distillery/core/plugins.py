"""Stage program discovery through Python entry points (ADR-0037).

Each entry point of ``distillery.stages`` names a ``StageProgram``. Plugins are found by
``distillery.core.api.plugin.load_plugin``.
"""

from importlib.metadata import entry_points

from distillery.core.api.plugin import PluginGroup
from distillery.core.api.program import StageProgram, StagePrograms
from distillery.core.api.stage import StageKind


def load_programs() -> StagePrograms:
    """The installed stage program of each stage kind. Raises ``TypeError`` for an entry point
    named after no stage kind, and for a kind that two installed packages both provide."""
    group = PluginGroup.STAGES.value
    programs: dict[StageKind, StageProgram] = {}
    for entry in entry_points(group=group):
        if entry.name not in StageKind:
            raise TypeError(f"entry point {group}:{entry.name} names no stage kind")
        kind = StageKind(entry.name)
        if kind in programs:
            raise TypeError(f"two installed packages provide the {kind} stage program")
        programs[kind] = entry.load()
    return programs
