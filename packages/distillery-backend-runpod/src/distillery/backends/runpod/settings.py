"""The ``backend:`` section of the user config for ``kind: runpod``."""

from pydantic import BaseModel, ConfigDict, Field, SecretStr


class RunpodSettings(BaseModel):
    """How to reach Runpod.

    Which offers a run may use (for example Secure Cloud only) is decided per run in the plan,
    not here.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    api_key: SecretStr
    """A reference such as ``secret://RUNPOD_API_KEY``, resolved by the core (ADR-0006)."""
    registry: str | None = None
    """The id of the Runpod registry credential pods pull a private node image with. ``None``
    means the image is public."""
    rest_url: str = "https://api.runpod.io/v2"
    timeout_seconds: float = Field(default=30, gt=0)
