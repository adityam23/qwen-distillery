"""Identifiers shared across the public API (ADR-0004)."""

from typing import NewType

RunId = NewType("RunId", str)
"""Identifies one run."""

StageKey = NewType("StageKey", str)
"""Content hash that identifies a stage and its cache entry (ADR-0004)."""

AttemptId = NewType("AttemptId", str)
"""Identifies one execution of a stage on one node."""
