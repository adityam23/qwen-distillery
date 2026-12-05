"""Identifiers shared across the public API (ADR-0004)."""

from typing import NewType

NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,62}$"
"""Run ids and stage names appear in store keys, pod names and tags, so they are restricted
to lower-case letters, digits, ``_`` and ``-``."""

RunId = NewType("RunId", str)
"""Identifies one run."""

StageName = NewType("StageName", str)
"""Names a stage within its plan, for example ``train_sft``. Fixed when the plan is made."""

StageKey = NewType("StageKey", str)
"""Content hash that identifies a stage's work and its cache entry (ADR-0004). Only known once
the stage's inputs exist."""

AttemptId = NewType("AttemptId", str)
"""Identifies one execution of a stage on one node."""
