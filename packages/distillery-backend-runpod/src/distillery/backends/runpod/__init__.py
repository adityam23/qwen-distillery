"""Runpod compute backend: on-demand GPU pods through Runpod's REST API v2 (ADR-0031)."""

from distillery.backends.runpod.backend import NAME, RunpodBackend, create
from distillery.backends.runpod.settings import RunpodSettings
from distillery.core.api import Plugin

PLUGIN = Plugin(RunpodSettings, create)
"""The ``runpod`` entry point of ``distillery.backends``."""

__all__ = ["NAME", "PLUGIN", "RunpodBackend", "RunpodSettings", "create"]
