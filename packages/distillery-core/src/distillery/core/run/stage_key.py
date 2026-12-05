"""Stage keys: content hashes that identify a stage's work and its cache entry (ADR-0004)."""

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from typing import cast

from pydantic import BaseModel, JsonValue
from pydantic_core import to_jsonable_python

from distillery.core.api.ids import StageKey
from distillery.core.api.stage import NonSemantic, StageKind


def semantic_params(params: BaseModel) -> dict[str, JsonValue]:
    """``params`` as JSON without the fields marked ``NonSemantic``, at any depth."""
    return {
        name: _semantic(getattr(params, name))
        for name, field in type(params).model_fields.items()
        if NonSemantic not in field.metadata
    }


def _semantic(value: object) -> JsonValue:
    if isinstance(value, BaseModel):
        return semantic_params(value)
    if isinstance(value, Mapping):
        return {str(k): _semantic(v) for k, v in cast(Mapping[object, object], value).items()}
    if isinstance(value, Sequence) and not isinstance(value, str | bytes):
        return [_semantic(v) for v in cast(Sequence[object], value)]
    return cast(JsonValue, to_jsonable_python(value))


def stage_key(
    kind: StageKind,
    params: BaseModel,
    input_hashes: Iterable[str],
    implementation_version: str,
    image_digest: str,
) -> StageKey:
    """``sha256(kind, canonical(params), sorted(input hashes), implementation version, image
    digest)``, as in ADR-0004."""
    payload = {
        "kind": kind.value,
        "params": semantic_params(params),
        "inputs": sorted(input_hashes),
        "implementation_version": implementation_version,
        "image_digest": image_digest,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return StageKey(hashlib.sha256(canonical.encode()).hexdigest())
