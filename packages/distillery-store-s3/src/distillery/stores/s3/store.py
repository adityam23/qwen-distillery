"""``ArtifactStore`` over any S3-compatible server (ADR-0020, ADR-0026).

Server-agnostic: only the S3 API, with no code path for a particular server. Objects larger
than ``multipart_threshold_mb`` are uploaded in parts, and the write condition is checked when
the upload is completed, so a large checkpoint commits as atomically as a small object.
"""

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from itertools import batched
from typing import TYPE_CHECKING, Any, BinaryIO, Final, cast

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from pydantic import Field

from distillery.core.api import FrozenModel
from distillery.core.api.mesh import mesh_proxy
from distillery.core.api.store import (
    ETag,
    NotModifiedError,
    ObjectInfo,
    ObjectNotFoundError,
    PreconditionFailedError,
    StoreError,
)

if TYPE_CHECKING:
    from mypy_boto3_s3.client import S3Client
    from mypy_boto3_s3.type_defs import CompletedPartTypeDef

_MB: Final = 1024 * 1024
_NOT_FOUND: Final = frozenset({"404", "NoSuchKey", "NotFound"})
_NOT_MODIFIED: Final = frozenset({"304", "NotModified"})
_PRECONDITION: Final = frozenset({"412", "PreconditionFailed", "ConditionalRequestConflict"})
_MAX_DELETE: Final = 1000
"""How many keys one ``DeleteObjects`` request may name."""


class S3Settings(FrozenModel):
    """The ``store:`` section of the user config for ``kind: s3``.

    Credentials are not settings: they come from the standard AWS sources (environment
    variables, or the named ``profile``).
    """

    bucket: str = Field(min_length=3)
    endpoint_url: str | None = None
    """The server's URL. ``None`` means AWS S3."""
    region: str = "us-east-1"
    prefix: str = ""
    """Prepended to every key, so several setups can share one bucket."""
    profile: str | None = None
    multipart_threshold_mb: int = Field(default=64, ge=5)
    """Objects at least this large are uploaded in parts of this size. S3 needs at least 5."""


class S3Store:
    def __init__(self, settings: S3Settings, client: "S3Client | None" = None) -> None:
        self._settings = settings
        self._client = client or make_client(settings)
        self._part_size = settings.multipart_threshold_mb * _MB

    def put(
        self,
        key: str,
        data: BinaryIO,
        *,
        if_match: ETag | None = None,
        if_none_match: bool = False,
    ) -> ETag:
        if if_match is not None and if_none_match:
            raise ValueError("if_match and if_none_match are mutually exclusive")
        condition = _condition(if_match, if_none_match)
        first = data.read(self._part_size)
        with _errors(key, conditional=bool(condition)):
            if len(first) < self._part_size:
                response = self._client.put_object(
                    Bucket=self._settings.bucket, Key=self._key(key), Body=first, **condition
                )
                return ETag(response["ETag"])
            return self._put_multipart(key, first, data, condition)

    def get(self, key: str, *, if_none_match: ETag | None = None) -> tuple[BinaryIO, ETag]:
        condition: dict[str, Any] = {} if if_none_match is None else {"IfNoneMatch": if_none_match}
        with _errors(key):
            response = self._client.get_object(
                Bucket=self._settings.bucket, Key=self._key(key), **condition
            )
        # StreamingBody is a readable binary stream; it streams large objects without buffering.
        return cast(BinaryIO, response["Body"]), ETag(response["ETag"])

    def head(self, key: str) -> ObjectInfo:
        with _errors(key):
            response = self._client.head_object(Bucket=self._settings.bucket, Key=self._key(key))
        return ObjectInfo(
            key=key,
            etag=ETag(response["ETag"]),
            size=response["ContentLength"],
            last_modified=response["LastModified"],
        )

    def list(self, prefix: str) -> Iterator[ObjectInfo]:
        pages = self._client.get_paginator("list_objects_v2").paginate(
            Bucket=self._settings.bucket, Prefix=self._key(prefix)
        )
        strip = len(self._settings.prefix)
        for page in pages:
            for item in page.get("Contents", []):
                yield ObjectInfo(
                    key=_listed(item.get("Key"), "Key")[strip:],
                    etag=ETag(_listed(item.get("ETag"), "ETag")),
                    size=_listed(item.get("Size"), "Size"),
                    last_modified=_listed(item.get("LastModified"), "LastModified"),
                )

    def delete(self, *keys: str) -> None:
        for batch in batched(keys, _MAX_DELETE):
            response = self._client.delete_objects(
                Bucket=self._settings.bucket,
                Delete={"Objects": [{"Key": self._key(key)} for key in batch], "Quiet": True},
            )
            if failed := response.get("Errors"):
                first = failed[0]
                raise StoreError(
                    f"could not delete {len(failed)} keys; "
                    f"{first.get('Key')}: {first.get('Code')} {first.get('Message')}"
                )

    def _put_multipart(
        self, key: str, first: bytes, rest: BinaryIO, condition: dict[str, Any]
    ) -> ETag:
        bucket, full_key = self._settings.bucket, self._key(key)
        upload_id = self._client.create_multipart_upload(Bucket=bucket, Key=full_key)["UploadId"]
        try:
            parts: list[CompletedPartTypeDef] = []
            chunk = first
            while chunk:
                number = len(parts) + 1
                response = self._client.upload_part(
                    Bucket=bucket, Key=full_key, UploadId=upload_id, PartNumber=number, Body=chunk
                )
                parts.append({"PartNumber": number, "ETag": response["ETag"]})
                chunk = rest.read(self._part_size)
            completed = self._client.complete_multipart_upload(
                Bucket=bucket,
                Key=full_key,
                UploadId=upload_id,
                MultipartUpload={"Parts": parts},
                **condition,
            )
        except BaseException:
            self._client.abort_multipart_upload(Bucket=bucket, Key=full_key, UploadId=upload_id)
            raise
        return ETag(completed["ETag"])

    def _key(self, key: str) -> str:
        return f"{self._settings.prefix}{key}"


def make_client(settings: S3Settings) -> "S3Client":
    """A client for the server and credentials ``settings`` name."""
    session = boto3.session.Session(profile_name=settings.profile)
    client: S3Client = session.client(
        "s3",
        endpoint_url=settings.endpoint_url,
        region_name=settings.region,
        config=Config(
            s3={"addressing_style": "path"},
            proxies=_proxies(mesh_proxy()),
            retries={"mode": "standard"},
            # Every put and get is single-object; checksums the server may not support are off.
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        ),
    )
    return client


def _proxies(url: str | None) -> dict[str, str] | None:
    return None if url is None else {"http": url, "https": url}


def _listed[T](value: T | None, field: str) -> T:
    if value is None:
        raise StoreError(f"the server listed an object without {field}")
    return value


def _condition(if_match: ETag | None, if_none_match: bool) -> dict[str, Any]:
    if if_none_match:
        return {"IfNoneMatch": "*"}
    if if_match is not None:
        return {"IfMatch": if_match}
    return {}


@contextmanager
def _errors(key: str, *, conditional: bool = False) -> Generator[None]:
    """Map S3 errors to store errors.

    A conditional read of an unchanged object fails with 304. A conditional write on a missing
    key fails with 404 on some servers and 412 on others; both are a failed precondition
    (ADR-0026). A 409 from a concurrent conditional write means another writer got there first,
    which is a failed precondition too.
    """
    try:
        yield
    except ClientError as error:
        code = str(error.response.get("Error", {}).get("Code", ""))
        status = str(error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", ""))
        codes = {code, status}
        if codes & _PRECONDITION or (conditional and codes & _NOT_FOUND):
            raise PreconditionFailedError(key) from error
        if codes & _NOT_FOUND:
            raise ObjectNotFoundError(key) from error
        if codes & _NOT_MODIFIED:
            raise NotModifiedError(key) from error
        raise
