"""The ``memory`` store and ``recording`` tracker plugins, so in-process nodes start like real ones.

A real node rebuilds its store and tracker from the sections the watcher puts in its
environment. ``node_environment`` gives an in-process node sections that name objects of this
process, so the node builds them through the same entry points and sees the test's own store
and tracker. The registry holds them weakly: an object lives only as long as its test.
"""

import json
import re
import uuid
import weakref
from collections.abc import Mapping
from pathlib import Path
from typing import Final

from pydantic import BaseModel, SecretStr

from distillery.core.api import FrozenModel
from distillery.core.api.plugin import Plugin, PluginGroup, load_plugin
from distillery.core.api.program import StageProgram
from distillery.core.api.stage import StageKind
from distillery.core.node import STORE_ENV, TRACKER_ENV, NodeEnvironment
from distillery.core.plugins import load_programs
from distillery.core.testing.store import InMemoryStore
from distillery.core.testing.tracker import RecordingTracker

MEMORY: Final = "memory"
RECORDING: Final = "recording"

_instances: weakref.WeakValueDictionary[str, object] = weakref.WeakValueDictionary()


class SharedInstance(FrozenModel):
    """The section of a ``memory`` store or ``recording`` tracker: which object it names."""

    instance: str


def _shared[T](kind: type[T]) -> Plugin[SharedInstance, T]:
    def create(section: SharedInstance) -> T:
        found = _instances.get(section.instance)
        if not isinstance(found, kind):
            raise LookupError(f"no {kind.__name__} {section.instance!r} in this process")
        return found

    return Plugin(SharedInstance, create)


MEMORY_STORE: Final = _shared(InMemoryStore)
RECORDING_TRACKER: Final = _shared(RecordingTracker)


def node_environment(
    store: InMemoryStore, tracker: RecordingTracker | None = None
) -> NodeEnvironment:
    """What a watcher gives in-process nodes so they work against ``store`` and ``tracker``."""
    secret_env = {STORE_ENV: _section(MEMORY, store)}
    if tracker is not None:
        secret_env[TRACKER_ENV] = _section(RECORDING, tracker)
    return NodeEnvironment(secret_env=secret_env)


def _section(kind: str, instance: InMemoryStore | RecordingTracker) -> SecretStr:
    name = uuid.uuid4().hex
    _instances[name] = instance
    return SecretStr(json.dumps({"kind": kind, "instance": name}))


def check_entry_point[C: BaseModel, T](
    group: PluginGroup, kind: str, plugin: Plugin[C, T], settings: Mapping[str, object]
) -> None:
    """Check that the entry point ``kind`` of ``group`` is ``plugin`` and that it builds from
    ``settings``, as the core loads it from a user config."""
    assert load_plugin(group, kind) is plugin
    plugin.build(settings)


def check_stage_entry_point(kind: StageKind, program: StageProgram) -> None:
    """Check that the installed stage program of ``kind`` is ``program``."""
    assert load_programs()[kind] is program


def check_engine_image(target: str, image: str) -> None:
    """Check that the ``target`` of the repository's ``images/Dockerfile`` starts from an image
    whose reference begins with ``image``, which names the engine release the stage checks for
    at start."""
    dockerfile = next(
        parent / "images" / "Dockerfile"
        for parent in Path(__file__).parents
        if (parent / "images" / "Dockerfile").is_file()
    )
    found = re.search(rf"^FROM (\S+) AS {re.escape(target)}$", dockerfile.read_text(), re.M)
    assert found is not None, f"images/Dockerfile has no target {target}"
    assert found[1].startswith(image), f"{target} starts from {found[1]}, not {image}"
