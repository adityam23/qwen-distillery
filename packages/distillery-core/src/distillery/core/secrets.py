"""``secret://`` references in plugin settings: resolving them and refusing plaintext secrets.

ADR-0006, ADR-0033: no config layer may hold a secret value. A setting is refused when it looks
like a credential (a known key prefix), and so is any value other than a reference in a field
the plugin types as ``SecretStr``, at any depth of nested models.
"""

import re
from collections.abc import Iterator
from types import UnionType
from typing import Final, Union, get_args, get_origin

from pydantic import BaseModel, JsonValue, SecretStr

from distillery.core.api.secrets import SECRET_SCHEME, SecretProvider, SecretRef

_CREDENTIAL: Final = re.compile(
    r"""^(
        sk-[A-Za-z0-9_-]{20,}            # OpenAI, OpenRouter, Anthropic
      | rpa_[A-Za-z0-9]{20,}             # Runpod
      | hf_[A-Za-z0-9]{20,}              # Hugging Face
      | tskey-[A-Za-z0-9-]{20,}          # Tailscale
      | gh[pousr]_[A-Za-z0-9]{20,}       # GitHub
      | github_pat_[A-Za-z0-9_]{20,}
      | (AKIA|ASIA)[0-9A-Z]{16}          # AWS access key id
      | xox[abpr]-[A-Za-z0-9-]{10,}      # Slack
    )$""",
    re.VERBOSE,
)


def resolve_secrets(value: JsonValue, provider: SecretProvider) -> JsonValue:
    """``value`` with every string that is a ``secret://`` reference replaced by its value."""
    if isinstance(value, str) and value.startswith(SECRET_SCHEME):
        return provider.get(SecretRef.parse(value)).get_secret_value()
    if isinstance(value, dict):
        return {k: resolve_secrets(v, provider) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_secrets(v, provider) for v in value]
    return value


def plaintext_secrets(settings: dict[str, JsonValue], model: type[BaseModel]) -> list[str]:
    """The paths of settings that hold a secret value instead of a ``secret://`` reference."""
    found = [path for path, text in _strings(settings, "") if _CREDENTIAL.match(text)]
    found += [path for path in _plain_secret_fields(settings, model, "") if path not in found]
    return found


def _plain_secret_fields(
    settings: dict[str, JsonValue], model: type[BaseModel], path: str
) -> Iterator[str]:
    """The paths of ``SecretStr`` fields of ``model``, and of the models it nests, that hold
    a value other than a ``secret://`` reference."""
    for name, field in model.model_fields.items():
        value, at = settings.get(name), f"{path}.{name}" if path else name
        if _is_secret(field.annotation):
            if isinstance(value, str) and not value.startswith(SECRET_SCHEME):
                yield at
        elif isinstance(value, dict):
            for nested in _models_in(field.annotation):
                yield from _plain_secret_fields(value, nested, at)


def _strings(value: JsonValue, path: str) -> Iterator[tuple[str, str]]:
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _strings(item, f"{path}.{key}" if path else key)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _strings(item, f"{path}[{index}]")


def _is_secret(annotation: object) -> bool:
    return SecretStr in _members(annotation)


def _models_in(annotation: object) -> list[type[BaseModel]]:
    return [
        member
        for member in _members(annotation)
        if isinstance(member, type) and issubclass(member, BaseModel)
    ]


def _members(annotation: object) -> tuple[object, ...]:
    """The types of a union annotation, or the annotation itself."""
    if get_origin(annotation) in (Union, UnionType):
        return get_args(annotation)
    return (annotation,)
