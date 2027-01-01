"""Teacher client for any OpenAI-compatible endpoint: OpenRouter, which reports costs, first, and
free tiers and self-hosted servers in the plain OpenAI dialect."""

from distillery.core.api import Plugin
from distillery.teachers.openai_compatible.client import (
    OpenAICompatibleSettings,
    OpenAICompatibleTeacher,
)

PLUGIN = Plugin(OpenAICompatibleSettings, OpenAICompatibleTeacher)
"""The ``openai_compatible`` entry point of ``distillery.teachers``."""

__all__ = ["PLUGIN", "OpenAICompatibleSettings", "OpenAICompatibleTeacher"]
