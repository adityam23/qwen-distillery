"""Reading the text and YAML files of downloaded problem sources, which are untrusted."""

import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import yaml


class FormatError(ValueError):
    """A file is missing or does not hold what it should; the message says which and why."""


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise FormatError(f"missing {path.name}") from None
    except UnicodeDecodeError:
        raise FormatError(f"{path.name} is not UTF-8") from None


def extract(archive: Path, destination: Path) -> None:
    """Extract the zip ``archive`` into ``destination``; ``zipfile`` keeps every member inside
    it."""
    try:
        with zipfile.ZipFile(archive) as opened:
            opened.extractall(destination)
    except zipfile.BadZipFile as error:
        raise FormatError(f"{archive.name} is not a zip: {error}") from None


def read_yaml(path: Path) -> Any:
    """The YAML document in ``path``, with an empty document read as an empty mapping."""
    try:
        return yaml.safe_load(read_text(path)) or {}
    except yaml.YAMLError as error:
        raise FormatError(f"{path.name} is not valid YAML: {error}") from None


def as_mapping(value: Any) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise FormatError(f"expected a mapping, got {type(value).__name__}")
    return cast(Mapping[str, Any], value)


def as_list(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise FormatError(f"expected a list, got {type(value).__name__}")
    return cast(list[Any], value)


def as_number(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        raise FormatError(f"expected a number, got {value!r}") from None
