import secrets
from io import BytesIO

import pytest

from distillery.core.api import ArtifactStore
from distillery.core.api.store import ETag, PreconditionFailedError
from distillery.core.config import UserConfig
from distillery.core.testing.contracts import ArtifactStoreContract
from distillery.stores.s3 import S3Settings, S3Store, make_client

pytestmark = pytest.mark.integration

LARGE = 11 * 1024 * 1024  # three parts of the 5 MB test threshold


class TestS3Store(ArtifactStoreContract):
    @pytest.fixture
    def store(self, s3_settings: S3Settings) -> ArtifactStore:
        return S3Store(s3_settings)

    @pytest.fixture
    def prefix(self) -> str:
        return f"{secrets.token_hex(4)}/"


@pytest.fixture
def store(s3_settings: S3Settings) -> S3Store:
    return S3Store(s3_settings)


@pytest.fixture
def key() -> str:
    return f"multipart/{secrets.token_hex(4)}"


def test_large_object_round_trips_in_parts(store: S3Store, key: str) -> None:
    data = secrets.token_bytes(LARGE)
    etag = store.put(key, BytesIO(data), if_none_match=True)
    assert etag.endswith('-3"')  # a multipart ETag counts its parts
    body, got = store.get(key)
    assert (body.read(), got) == (data, etag)


def test_multipart_completion_is_conditional(store: S3Store, key: str) -> None:
    first = store.put(key, BytesIO(secrets.token_bytes(LARGE)), if_none_match=True)
    with pytest.raises(PreconditionFailedError):
        store.put(key, BytesIO(secrets.token_bytes(LARGE)), if_none_match=True)
    with pytest.raises(PreconditionFailedError):
        store.put(key, BytesIO(secrets.token_bytes(LARGE)), if_match=ETag('"stale"'))
    assert store.head(key).etag == first
    second = store.put(key, BytesIO(secrets.token_bytes(LARGE)), if_match=first)
    assert store.head(key).etag == second


def test_failed_multipart_leaves_no_upload_behind(
    store: S3Store, s3_settings: S3Settings, key: str
) -> None:
    store.put(key, BytesIO(b"x"))
    with pytest.raises(PreconditionFailedError):
        store.put(key, BytesIO(secrets.token_bytes(LARGE)), if_none_match=True)
    uploads = make_client(s3_settings).list_multipart_uploads(
        Bucket=s3_settings.bucket, Prefix=s3_settings.prefix + key
    )
    assert uploads.get("Uploads", []) == []


def test_config_builds_the_store_through_its_entry_point(s3_settings: S3Settings) -> None:
    config = UserConfig.model_validate(
        {
            "store": {"kind": "s3", **s3_settings.model_dump(exclude_none=True)},
            "backend": {"kind": "unused"},
        }
    )
    assert isinstance(config.make_store(config.make_secrets()), S3Store)
