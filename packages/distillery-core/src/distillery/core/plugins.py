"""Plugin discovery through Python entry points (ADR-0005).

Each entry point names a ``Plugin``: the model of its config section and a factory that
turns a validated section into an implementation.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from importlib.metadata import entry_points

from pydantic import BaseModel


class PluginGroup(StrEnum):
    BACKENDS = "distillery.backends"
    STORES = "distillery.stores"


@dataclass(frozen=True, slots=True)
class Plugin[C: BaseModel, T]:
    config_model: type[C]
    create: Callable[[C], T]

    def build(self, settings: dict[str, object]) -> T:
        """Validate ``settings`` against the config model and create the implementation."""
        return self.create(self.config_model.model_validate(settings))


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
