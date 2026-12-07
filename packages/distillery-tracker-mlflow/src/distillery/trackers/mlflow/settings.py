"""The ``tracker:`` section of the user config for ``kind: mlflow``."""

from pydantic import Field

from distillery.core.api import FrozenModel


class MlflowSettings(FrozenModel):
    url: str = Field(min_length=1)
    """The MLflow tracking server, such as ``http://mlflow.tailnet.example:5000``."""
    experiment: str = Field(default="distillery", min_length=1)
    """The experiment runs are tracked in; created if missing."""
    timeout_seconds: float = Field(default=10, gt=0)
