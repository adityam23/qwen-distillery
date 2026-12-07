"""S3Store against a stubbed client: error mapping, prefixes and multipart clean-up."""

from collections.abc import Iterator
from datetime import UTC, datetime
from io import BytesIO

import boto3
import pytest
from botocore.stub import ANY, Stubber

from distillery.core.api import PluginGroup
from distillery.core.api.mesh import MESH_PROXY_ENV
from distillery.core.api.store import (
    ETag,
    ObjectNotFoundError,
    PreconditionFailedError,
    StoreError,
)
from distillery.core.testing import check_entry_point
from distillery.stores.s3 import PLUGIN, S3Settings, S3Store
from distillery.stores.s3.store import make_client

PROXY = "http://localhost:1055"

SETTINGS = S3Settings(bucket="bucket", prefix="p/", multipart_threshold_mb=5)
PART = 5 * 1024 * 1024


@pytest.fixture
def stub() -> Iterator[Stubber]:
    client = boto3.session.Session().client(
        "s3", region_name="us-east-1", aws_access_key_id="k", aws_secret_access_key="s"
    )
    with Stubber(client) as stubber:
        yield stubber
        stubber.assert_no_pending_responses()


@pytest.fixture
def store(stub: Stubber) -> S3Store:
    return S3Store(SETTINGS, client=stub.client)  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize(
    ("code", "status"), [("PreconditionFailed", 412), ("ConditionalRequestConflict", 409)]
)
def test_conflicts_are_failed_preconditions(
    stub: Stubber, store: S3Store, code: str, status: int
) -> None:
    stub.add_client_error("put_object", code, http_status_code=status)
    with pytest.raises(PreconditionFailedError):
        store.put("a", BytesIO(b"x"), if_none_match=True)


def test_missing_key_is_a_failed_precondition_only_for_conditional_requests(
    stub: Stubber, store: S3Store
) -> None:
    stub.add_client_error("put_object", "NoSuchKey", http_status_code=404)
    stub.add_client_error("get_object", "NoSuchKey", http_status_code=404)
    stub.add_client_error("head_object", "404", http_status_code=404)
    with pytest.raises(PreconditionFailedError):
        store.put("a", BytesIO(b"x"), if_match=ETag('"e"'))
    with pytest.raises(ObjectNotFoundError):
        store.get("a")
    with pytest.raises(ObjectNotFoundError):
        store.head("a")


def test_other_errors_pass_through(stub: Stubber, store: S3Store) -> None:
    stub.add_client_error("get_object", "AccessDenied", http_status_code=403)
    with pytest.raises(Exception, match="AccessDenied"):
        store.get("a")


def test_keys_carry_the_prefix_and_listing_strips_it(stub: Stubber, store: S3Store) -> None:
    stub.add_response(
        "put_object",
        {"ETag": '"e"'},
        {"Bucket": "bucket", "Key": "p/runs/a", "Body": ANY, "IfNoneMatch": "*"},
    )
    stub.add_response(
        "list_objects_v2",
        {
            "Contents": [
                {"Key": "p/runs/a", "ETag": '"e"', "Size": 1, "LastModified": datetime.now(UTC)}
            ],
            "IsTruncated": False,
        },
        {"Bucket": "bucket", "Prefix": "p/runs/"},
    )
    assert store.put("runs/a", BytesIO(b"x"), if_none_match=True) == '"e"'
    assert [info.key for info in store.list("runs/")] == ["runs/a"]


def test_a_listing_without_required_fields_is_an_error(stub: Stubber, store: S3Store) -> None:
    stub.add_response("list_objects_v2", {"Contents": [{"Key": "p/a"}], "IsTruncated": False})
    with pytest.raises(Exception, match="without ETag"):
        list(store.list(""))


def test_failed_multipart_upload_is_aborted(stub: Stubber, store: S3Store) -> None:
    stub.add_response("create_multipart_upload", {"UploadId": "u"})
    stub.add_response("upload_part", {"ETag": '"1"'})
    stub.add_response("upload_part", {"ETag": '"2"'})
    stub.add_client_error("complete_multipart_upload", "PreconditionFailed", http_status_code=412)
    stub.add_response(
        "abort_multipart_upload", {}, {"Bucket": "bucket", "Key": "p/big", "UploadId": "u"}
    )
    with pytest.raises(PreconditionFailedError):
        store.put("big", BytesIO(b"x" * (PART + 1)), if_none_match=True)


@pytest.mark.parametrize(
    ("proxy", "proxies"),
    [(None, None), (PROXY, {"http": PROXY, "https": PROXY})],
)
def test_the_client_goes_through_the_mesh_proxy_on_mesh_nodes(
    monkeypatch: pytest.MonkeyPatch, proxy: str | None, proxies: dict[str, str] | None
) -> None:
    if proxy is not None:
        monkeypatch.setenv(MESH_PROXY_ENV, proxy)
    client = make_client(S3Settings(bucket="bucket"))
    assert vars(client.meta.config)["proxies"] == proxies  # not in the botocore stubs


def test_the_s3_entry_point_builds_a_store() -> None:
    check_entry_point(PluginGroup.STORES, "s3", PLUGIN, {"bucket": "bucket"})


def test_delete_sends_the_keys_a_thousand_at_a_time(stub: Stubber, store: S3Store) -> None:
    keys = [f"k{n}" for n in range(1001)]
    for batch in (keys[:1000], keys[1000:]):
        objects = [{"Key": f"p/{key}"} for key in batch]
        stub.add_response(
            "delete_objects",
            {},
            {"Bucket": "bucket", "Delete": {"Objects": objects, "Quiet": True}},
        )
    store.delete(*keys)


def test_keys_the_server_could_not_delete_raise(stub: Stubber, store: S3Store) -> None:
    stub.add_response(
        "delete_objects", {"Errors": [{"Key": "p/a", "Code": "AccessDenied", "Message": "no"}]}
    )
    with pytest.raises(StoreError, match="could not delete 1 keys; p/a: AccessDenied no"):
        store.delete("a")
