"""Nodes on the tailnet (ADR-0030).

A node of a config with a ``node.mesh`` section joins the tailnet in userspace mode, where other
tailnet hosts are reachable only through the HTTP proxy ``tailscaled`` serves on the node. The
core tells the node that proxy's address in ``MESH_PROXY_ENV``, and every plugin sends its HTTP
requests through ``mesh_proxy()``. The proxy also reaches public hosts, so a plugin need not know
which of its services are on the tailnet.
"""

import os
from typing import Final

MESH_PROXY_ENV: Final = "DISTILLERY_MESH_PROXY"
"""The URL of the node's tailnet proxy; unset off the tailnet, such as on the operator's
machine."""


def mesh_proxy() -> str | None:
    """The proxy this process's plugin requests go through, or ``None`` to connect directly."""
    return os.environ.get(MESH_PROXY_ENV) or None
