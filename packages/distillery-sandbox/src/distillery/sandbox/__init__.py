"""Sandbox pools for executing untrusted code (ADR-0015, ADR-0029)."""

from distillery.core.api import Plugin
from distillery.sandbox.pool import LocalSandbox, LocalSandboxSettings, SandboxUnavailableError

LOCAL = Plugin(LocalSandboxSettings, LocalSandbox)
"""The ``local`` entry point of ``distillery.sandboxes``."""

__all__ = ["LOCAL", "LocalSandbox", "LocalSandboxSettings", "SandboxUnavailableError"]
