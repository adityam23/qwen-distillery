"""Plugin discovery through Python entry points (ADR-0005, ADR-0037).

Each entry point of a plugin group names a ``Plugin`` (``distillery.core.api.plugin``); each one
of ``distillery.stages`` names a ``StageProgram``.
"""

from importlib.metadata import entry_points

from pydantic import BaseModel

from distillery.core.api.plugin import Plugin, PluginGroup
from distillery.core.api.program import StageProgram, StagePrograms
from distillery.core.api.stage import StageKind


class UnknownPluginError(LookupError):
    pass


def load_plugin(group: PluginGroup, name: str) -> Plugin[BaseModel, object]:
    """The plugin ``name`` of ``group``. Raises ``UnknownPluginError`` naming the ones found."""
    found = entry_points(group=group.value)
    matches = found.select(name=name)
    if not matches:
        available = ", ".join(sorted(found.names)) or "none installed"
        raise UnknownPluginError(f"no {group.value} plugin {name!r} (available: {available})")
    plugin = next(iter(matches)).load()
    if not isinstance(plugin, Plugin):
        raise TypeError(f"entry point {group.value}:{name} is not a Plugin")
    return plugin  # pyright: ignore[reportUnknownVariableType]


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
