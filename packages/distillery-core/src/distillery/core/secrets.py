"""``secret://`` references in plugin settings: resolving them and refusing plaintext secrets.

ADR-0006, ADR-0033: no config layer may hold a secret value. A setting is refused when it looks
like a credential (a known key prefix), and so is any value other than a reference in a field
the plugin types as ``SecretStr``.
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
    found += [
        name
        for name, field in model.model_fields.items()
        if _is_secret(field.annotation)
        and isinstance(text := settings.get(name), str)
        and not text.startswith(SECRET_SCHEME)
        and name not in found
    ]
    return found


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
    if annotation is SecretStr:
        return True
    if get_origin(annotation) in (Union, UnionType):
        return SecretStr in get_args(annotation)
    return False
