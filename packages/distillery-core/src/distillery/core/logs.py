"""How the platform's own processes log."""

import logging
from typing import Final

LOG_FORMAT: Final = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def log_to_stderr() -> None:
    """Log ``INFO`` and above to stderr in ``LOG_FORMAT``, as each of the platform's processes
    does."""
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT)
