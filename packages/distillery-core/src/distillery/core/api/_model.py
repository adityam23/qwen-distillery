"""Base classes for the data models of the public API (ADR-0005, ADR-0006)."""

from pydantic import BaseModel, ConfigDict


class FrozenModel(BaseModel):
    """Immutable data model. Unknown fields are errors.

    Values are coerced as pydantic does by default, so settings and params read from YAML or
    JSON validate without exact types.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")


class ApiModel(FrozenModel):
    """Immutable, strictly validated data model. Unknown fields are errors."""

    model_config = ConfigDict(strict=True)
