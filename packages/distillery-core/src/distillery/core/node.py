"""What every stage node is given besides its command: the store it works against and the
environment variables of the user config's ``node`` section (ADR-0010).

The watcher builds a ``NodeEnvironment`` once from the user config and passes it to every node
it starts; the supervisor on the node rebuilds the store from ``STORE_ENV``.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

from pydantic import SecretStr

STORE_ENV: Final = "DISTILLERY_STORE"
"""Holds the node's store section, as JSON with its ``secret://`` references resolved."""


@dataclass(frozen=True, slots=True)
class NodeEnvironment:
    env: Mapping[str, str] = field(default_factory=dict[str, str])
    secret_env: Mapping[str, SecretStr] = field(default_factory=dict[str, SecretStr])
