"""Base class for the data models of the public API (ADR-0005, ADR-0006)."""

from pydantic import BaseModel, ConfigDict


class ApiModel(BaseModel):
    """Immutable, strictly validated data model. Unknown fields are errors."""

    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")
