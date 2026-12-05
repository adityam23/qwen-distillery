"""MLflow tracker over MLflow's REST API."""

from distillery.core.api import Plugin
from distillery.trackers.mlflow.rest import MlflowApi, MlflowError
from distillery.trackers.mlflow.settings import MlflowSettings
from distillery.trackers.mlflow.tracker import MlflowStageRun, MlflowTracker

PLUGIN = Plugin(MlflowSettings, MlflowTracker)
"""The ``mlflow`` entry point of ``distillery.trackers``."""

__all__ = [
    "PLUGIN",
    "MlflowApi",
    "MlflowError",
    "MlflowSettings",
    "MlflowStageRun",
    "MlflowTracker",
]
