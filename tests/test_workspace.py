"""Structural checks of the uv workspace layout (ADR-0003, ADR-0025)."""

import tomllib
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = sorted(p for p in (ROOT / "packages").iterdir() if (p / "pyproject.toml").is_file())


def _project(package_dir: Path) -> dict[str, Any]:
    with (package_dir / "pyproject.toml").open("rb") as f:
        data: dict[str, Any] = tomllib.load(f)
    return data["project"]


def _root() -> dict[str, Any]:
    with (ROOT / "pyproject.toml").open("rb") as f:
        data: dict[str, Any] = tomllib.load(f)
    return data


def test_workspace_has_packages() -> None:
    assert PACKAGES


@pytest.mark.parametrize("package_dir", PACKAGES, ids=lambda p: p.name)
def test_package_metadata(package_dir: Path) -> None:
    project = _project(package_dir)
    assert project["name"] == package_dir.name
    assert project["name"].startswith("distillery-")
    assert project["license"] == "Apache-2.0"
    assert project["requires-python"] == ">=3.12"


@pytest.mark.parametrize("package_dir", PACKAGES, ids=lambda p: p.name)
def test_distillery_is_a_namespace_package(package_dir: Path) -> None:
    """An ``__init__.py`` in a shared namespace level would shadow every other package."""
    namespace = package_dir / "src" / "distillery"
    assert namespace.is_dir()
    assert not (namespace / "__init__.py").exists()
    for level in namespace.iterdir():
        if level.is_dir() and level.name in {
            "engines",
            "backends",
            "stores",
            "trackers",
            "secrets",
            "notifiers",
            "teachers",
            "models",
            "domains",
        }:
            assert not (level / "__init__.py").exists(), f"{level} must stay a namespace"


@pytest.mark.parametrize("package_dir", PACKAGES, ids=lambda p: p.name)
def test_package_is_typed(package_dir: Path) -> None:
    assert list((package_dir / "src").rglob("py.typed")), "missing PEP 561 py.typed marker"


@pytest.mark.parametrize("package_dir", PACKAGES, ids=lambda p: p.name)
def test_package_is_a_workspace_member(package_dir: Path) -> None:
    root = _root()
    assert package_dir.name in root["project"]["dependencies"]
    assert root["tool"]["uv"]["sources"][package_dir.name] == {"workspace": True}


def test_python_version_pin_matches_adr() -> None:
    assert (ROOT / ".python-version").read_text().strip() == "3.12"
