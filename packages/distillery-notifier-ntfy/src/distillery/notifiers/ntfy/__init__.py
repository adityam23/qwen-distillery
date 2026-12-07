"""ntfy notifier."""

from distillery.core.api import Plugin
from distillery.notifiers.ntfy.notifier import NtfyError, NtfyNotifier, NtfySettings

PLUGIN = Plugin(NtfySettings, NtfyNotifier)
"""The ``ntfy`` entry point of ``distillery.notifiers``."""

__all__ = ["PLUGIN", "NtfyError", "NtfyNotifier", "NtfySettings"]
