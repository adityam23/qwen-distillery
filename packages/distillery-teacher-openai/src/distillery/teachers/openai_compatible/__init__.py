"""Teacher client for any OpenAI-compatible endpoint that reports costs, OpenRouter first."""

from distillery.core.api import Plugin
from distillery.teachers.openai_compatible.client import (
    OpenAICompatibleSettings,
    OpenAICompatibleTeacher,
)

PLUGIN = Plugin(OpenAICompatibleSettings, OpenAICompatibleTeacher)
"""The ``openai_compatible`` entry point of ``distillery.teachers``."""

__all__ = ["PLUGIN", "OpenAICompatibleSettings", "OpenAICompatibleTeacher"]
