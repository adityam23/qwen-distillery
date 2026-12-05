import os
import secrets
import shutil
import subprocess
import time
from collections.abc import Iterator

import pytest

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
        yield S3Settings(
            bucket=os.environ["DISTILLERY_S3_TEST_BUCKET"],
            endpoint_url=endpoint,
            prefix=run_prefix,
            multipart_threshold_mb=5,
        )
        return
    docker = shutil.which("docker")
    if docker is None:
        pytest.skip("needs docker, or DISTILLERY_S3_TEST_ENDPOINT")
    access, secret = secrets.token_hex(8), secrets.token_hex(16)
    container = subprocess.run(
        [docker, "run", "-d", "--rm", "-p", "127.0.0.1::9000",
         "-e", f"RUSTFS_ACCESS_KEY={access}", "-e", f"RUSTFS_SECRET_KEY={secret}",
         RUSTFS_IMAGE],
        check=True, capture_output=True, text=True,
    ).stdout.strip()  # fmt: skip
    try:
        port = (
            subprocess.run(
                [docker, "port", container, "9000"], check=True, capture_output=True, text=True
            )
            .stdout.split(":")[-1]
            .strip()
        )
        with pytest.MonkeyPatch.context() as env:
            env.setenv("AWS_ACCESS_KEY_ID", access)
            env.setenv("AWS_SECRET_ACCESS_KEY", secret)
            env.delenv("AWS_PROFILE", raising=False)
            settings = S3Settings(
                bucket="conformance",
                endpoint_url=f"http://127.0.0.1:{port}",
                prefix=run_prefix,
                multipart_threshold_mb=5,
            )
            _create_bucket(settings)
            yield settings
    finally:
        subprocess.run([docker, "rm", "-f", container], check=False, capture_output=True)


def _create_bucket(settings: S3Settings, timeout: float = 30) -> None:
    client = make_client(settings)
    deadline = time.monotonic() + timeout
    while True:
        try:
            client.create_bucket(Bucket=settings.bucket)
            return
        except Exception:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.5)
