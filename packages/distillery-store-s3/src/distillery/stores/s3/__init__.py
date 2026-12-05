"""S3-compatible artifact store (Cloudflare R2, RustFS, …)."""

from distillery.core.api import Plugin
from distillery.stores.s3.store import S3Settings, S3Store, make_client

PLUGIN = Plugin(S3Settings, S3Store)
"""The ``s3`` entry point of ``distillery.stores``."""

__all__ = ["PLUGIN", "S3Settings", "S3Store", "make_client"]
