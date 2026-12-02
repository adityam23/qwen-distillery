"""Plugin discovery through Python entry points (ADR-0005).

Each entry point names a ``Plugin`` (``distillery.core.api.plugin``).
"""

from importlib.metadata import entry_points

from pydantic import BaseModel

from distillery.core.api.plugin import Plugin, PluginGroup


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
