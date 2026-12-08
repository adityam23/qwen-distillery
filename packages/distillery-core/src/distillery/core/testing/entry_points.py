"""Fake entry points, for tests of how the core finds plugins and stage programs.

Needs the ``testing`` extra (pytest).
"""

import sys
import types
from collections.abc import Sequence
from importlib.metadata import EntryPoint, EntryPoints
from typing import Final

import pytest

from distillery.core.api.plugin import PluginGroup

_FAKE_MODULE: Final = "distillery_fake_entry_points"


def fake_entry_points(
    monkeypatch: pytest.MonkeyPatch, entries: Sequence[tuple[PluginGroup, str, object]]
) -> None:
    """Make ``entries`` the only installed entry points: each a group, a name and the object
    the entry point names."""
    module = types.ModuleType(_FAKE_MODULE)
    found: list[EntryPoint] = []
    for index, (group, name, target) in enumerate(entries):
        attribute = f"entry_{index}"
        setattr(module, attribute, target)
        found.append(EntryPoint(name, f"{_FAKE_MODULE}:{attribute}", group.value))
    monkeypatch.setitem(sys.modules, _FAKE_MODULE, module)

    def entry_points(group: str) -> EntryPoints:
        return EntryPoints(entry for entry in found if entry.group == group)

    for module in ("distillery.core.plugins", "distillery.core.api.plugin"):
        monkeypatch.setattr(f"{module}.entry_points", entry_points)
