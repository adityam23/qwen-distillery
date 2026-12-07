"""Settings of a ``train_sft`` stage (ADR-0038)."""

from datetime import timedelta
from typing import Annotated, Final

from pydantic import Field

from distillery.core.api import FrozenModel, NonSemantic

HUB_COMMIT_PATTERN: Final = r"^[0-9a-f]{40}$"
"""A full Hugging Face Hub commit hash, which pins a model or dataset to one exact revision."""

DEFAULT_LORA_TARGETS: Final = ("q_proj", "k_proj", "v_proj", "o_proj", "down_proj", "up_proj")
"""The attention and MLP projections Axolotl's Qwen3.5 examples train."""


class TrainSftParams(FrozenModel):
    """LoRA supervised fine-tuning of a Hugging Face Hub model on a Hub chat dataset.

    The model and the dataset are pinned to a commit, so the same settings always train on the
    same weights and examples, as the stage key assumes.
    """

    base_model: str = Field(min_length=1)
    """The Hub repository of the model to fine-tune, for example ``Qwen/Qwen3.5-9B``."""
    base_model_revision: str = Field(pattern=HUB_COMMIT_PATTERN)
    chat_template: str = Field(min_length=1)
    """The Axolotl chat template that renders the conversations, for example ``qwen3_5``."""
    dataset: str = Field(min_length=1)
    """The Hub repository of the chat dataset."""
    dataset_revision: str = Field(pattern=HUB_COMMIT_PATTERN)
    dataset_file: str = Field(min_length=1)
    """The data file, by path in the dataset repository, to train on, for example
    ``data/exercism.jsonl``. Only this file is downloaded, where naming one of the dataset's
    splits would download the files of every split."""
    messages_field: str = Field(default="messages", min_length=1)
    """The column that holds each example's conversation, as a list of role and content
    messages."""
    max_examples: int = Field(ge=1)
    """How many examples, from the start of the data file, to train on."""
    sequence_len: int = Field(default=4096, ge=1)
    lora_r: int = Field(default=16, ge=1)
    lora_alpha: int = Field(default=32, ge=1)
    lora_dropout: float = Field(default=0.0, ge=0, lt=1)
    lora_target_modules: tuple[str, ...] = Field(default=DEFAULT_LORA_TARGETS, min_length=1)
    learning_rate: float = Field(default=2e-4, gt=0)
    warmup_ratio: float = Field(default=0.05, ge=0, lt=1)
    num_epochs: int = Field(default=1, ge=1)
    micro_batch_size: int = Field(default=1, ge=1)
    gradient_accumulation_steps: int = Field(default=8, ge=1)
    save_steps: Annotated[int, NonSemantic, Field(ge=1)] = 50
    """How many optimizer steps apart checkpoints are saved."""
    estimated_startup: Annotated[timedelta, NonSemantic] = timedelta(minutes=15)
    """The planner's guess of how long downloading and loading the model and preparing the
    dataset take."""
    estimated_seconds_per_example: Annotated[float, NonSemantic, Field(gt=0)] = 3.0
    """The planner's guess of how long training on one example for one epoch takes."""
