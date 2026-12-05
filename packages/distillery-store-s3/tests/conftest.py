import os
import secrets
from collections.abc import Iterator

import pytest

from distillery.core.testing.services import Container, throwaway_container
from distillery.stores.s3 import S3Settings, make_client

RUSTFS_IMAGE = "docker.io/rustfs/rustfs:1.0.7-glibc"


@pytest.fixture(scope="session")
def s3_settings() -> Iterator[S3Settings]:
    """A bucket to test against, and AWS credentials for it in the environment.

    With ``DISTILLERY_S3_TEST_ENDPOINT`` and ``DISTILLERY_S3_TEST_BUCKET`` set, the tests use
    that server and the credentials already in the environment. Otherwise they start a
    throwaway RustFS container.
    """
    run_prefix = f"conformance/{secrets.token_hex(4)}/"
    endpoint = os.environ.get("DISTILLERY_S3_TEST_ENDPOINT")
    if endpoint:
        yield _settings(os.environ["DISTILLERY_S3_TEST_BUCKET"], endpoint, run_prefix)
        return
    access, secret = secrets.token_hex(8), secrets.token_hex(16)
    rustfs = Container(
        RUSTFS_IMAGE, 9000, env={"RUSTFS_ACCESS_KEY": access, "RUSTFS_SECRET_KEY": secret}
    )
    with pytest.MonkeyPatch.context() as env:
        env.setenv("AWS_ACCESS_KEY_ID", access)
        env.setenv("AWS_SECRET_ACCESS_KEY", secret)
        env.delenv("AWS_PROFILE", raising=False)

        def create_bucket(url: str) -> None:
            settings = _settings("conformance", url, run_prefix)
            make_client(settings).create_bucket(Bucket=settings.bucket)

        with throwaway_container(rustfs, create_bucket) as url:
            yield _settings("conformance", url, run_prefix)


def _settings(bucket: str, endpoint: str, prefix: str) -> S3Settings:
    return S3Settings(bucket=bucket, endpoint_url=endpoint, prefix=prefix, multipart_threshold_mb=5)
