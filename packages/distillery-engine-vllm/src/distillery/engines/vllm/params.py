"""Settings of an ``eval`` stage (ADR-0042, ADR-0044, ADR-0060)."""

from pydantic import Field

from distillery.core.api import (
    CheckpointedParams,
    FixedDurationParams,
    HubModelParams,
    PluginSection,
    SandboxParams,
)


class EvalParams(HubModelParams, FixedDurationParams, CheckpointedParams, SandboxParams):
    """Scores a Hub model on one eval suite of a domain.

    A stage that needs a ``train_sft`` stage scores the base model with that stage's adapter
    merged in; one that needs no stage scores the base model itself, which is the baseline.
    """

    domain: PluginSection
    """The domain plugin whose suite is scored, with its settings, such as the coding set's
    repository and revision."""
    suite: str = Field(min_length=1)
    """The name of the domain's eval suite to score, for example the coding domain's
    ``fixed``."""
    thinking: bool = True
    """Whether the chat template lets the model think before it answers. A run's baseline and
    final eval must use the same mode (ADR-0042)."""
    max_tokens: int = Field(ge=1)
    """The most tokens the model may generate per answer, thinking included. An answer cut off
    at this length is scored as it is."""
    samples: int = Field(default=4, ge=1)
    """How many answers are drawn per problem; the score is their mean pass@1."""
    temperature: float = Field(default=0.6, ge=0)
    top_p: float = Field(default=0.95, gt=0, le=1)
    """Only the most likely tokens whose probabilities add up to this are sampled from."""
    top_k: int = Field(default=20, ge=1)
    """Only this many of the most likely tokens are sampled from. The defaults of ``top_p`` and
    ``top_k`` are those Qwen recommends for coding with thinking on, which Qwen3.5 does not ship
    in a generation config."""
