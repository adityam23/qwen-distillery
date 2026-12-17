"""Walking the files of a local directory."""

from pathlib import Path


def files_under(root: Path) -> list[Path]:
    """Every file under ``root``, at any depth, in path order."""
    return sorted(path for path in root.rglob("*") if path.is_file())
