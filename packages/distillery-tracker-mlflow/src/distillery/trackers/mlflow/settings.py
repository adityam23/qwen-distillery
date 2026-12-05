"""The ``tracker:`` section of the user config for ``kind: mlflow``."""

from pydantic import BaseModel, ConfigDict, Field


class MlflowSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    url: str = Field(min_length=1)
    """The MLflow tracking server, such as ``http://mlflow.tailnet.example:5000``."""
    experiment: str = Field(default="distillery", min_length=1)
    """The experiment runs are tracked in; created if missing."""
    proxy_url: str | None = None
    """An HTTP proxy for the tracker's requests only, such as the local ``tailscaled`` proxy of
    a node that reaches MLflow over the tailnet (ADR-0030)."""
    timeout_seconds: float = Field(default=10, gt=0)
