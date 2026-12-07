"""What every stage node runs, ``supervisor_command``, and what it is given besides: the store it
works against, the tracker it writes to, how it joins the tailnet and the environment variables
of the user config's ``node`` section (ADR-0030, ADR-0033).

The watcher builds a ``NodeEnvironment`` once from the user config and passes it to every node
it starts; the supervisor on the node rebuilds the store from ``STORE_ENV`` and the tracker from
``TRACKER_ENV``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from pydantic import SecretStr

from distillery.core.api.backend import NodeTags
from distillery.core.api.mesh import MESH_PROXY_ENV

STORE_ENV: Final = "DISTILLERY_STORE"
"""Holds the node's store section, as JSON with its ``secret://`` references resolved."""

TRACKER_ENV: Final = "DISTILLERY_TRACKER"
"""Holds the node's tracker section like ``STORE_ENV``; unset if there is no tracker."""

MESH_AUTH_KEY_ENV: Final = "TS_AUTHKEY"
"""Holds the key the node joins the tailnet with, read by the node image's entrypoint."""

MESH_PROXY: Final = "http://localhost:1055"
"""Where the entrypoint has ``tailscaled`` serve its HTTP proxy, given to nodes in
``MESH_PROXY_ENV``."""

RESERVED_ENV: Final = frozenset({STORE_ENV, TRACKER_ENV, MESH_AUTH_KEY_ENV, MESH_PROXY_ENV})
"""Variables the core sets on nodes, which ``node.env`` cannot set."""


@dataclass(frozen=True, slots=True)
class NodeEnvironment:
    env: Mapping[str, str] = field(default_factory=dict[str, str])
    secret_env: Mapping[str, SecretStr] = field(default_factory=dict[str, SecretStr])


def supervisor_command(tags: NodeTags) -> tuple[str, ...]:
    """The command a node runs to supervise the attempt ``tags`` names."""
    return (
        "distillery-supervisor",
        "--run",
        tags.run_id,
        "--stage",
        tags.stage,
        "--attempt",
        tags.attempt_id,
    )
