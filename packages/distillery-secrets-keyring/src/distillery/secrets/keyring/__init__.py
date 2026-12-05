"""Local secret provider: the OS keyring, with a ``.env`` file as fallback (ADR-0019)."""

from distillery.core.api import Plugin
from distillery.secrets.keyring.provider import KeyringSecrets, KeyringSettings

PLUGIN = Plugin(KeyringSettings, KeyringSecrets)
"""The ``keyring`` entry point of ``distillery.secrets``."""

__all__ = ["PLUGIN", "KeyringSecrets", "KeyringSettings"]
