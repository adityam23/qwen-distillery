from importlib.metadata import version

import distillery.core


def test_version_matches_distribution_metadata() -> None:
    assert distillery.core.__version__ == version("distillery-core")
