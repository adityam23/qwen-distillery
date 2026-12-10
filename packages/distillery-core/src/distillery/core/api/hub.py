"""Models and datasets on the Hugging Face Hub, pinned to a commit."""

from typing import Final

from pydantic import Field

from distillery.core.api._model import FrozenModel

HUB_COMMIT_PATTERN: Final = r"^[0-9a-f]{40}$"
"""A full Hugging Face Hub commit hash, which pins a model or dataset to one exact revision."""

HUB_REPOSITORY_PATTERN: Final = r"^[\w.-]+/[\w.-]+$"
"""A Hugging Face Hub repository: its owner and its name, such as ``Qwen/Qwen3.5-9B``."""


class HubModelParams(FrozenModel):
    """Stage settings that name a Hub model pinned to a commit, so the same settings always
    load the same weights, as the stage key assumes."""

    base_model: str = Field(pattern=HUB_REPOSITORY_PATTERN)
    """The Hub repository of the model, for example ``Qwen/Qwen3.5-9B``."""
    base_model_revision: str = Field(pattern=HUB_COMMIT_PATTERN)
