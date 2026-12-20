"""Models kept in the store as JSON documents, one per key."""

from io import BytesIO

from pydantic import BaseModel

from distillery.core.api.store import ArtifactStore, ETag, ObjectNotFoundError


def put_document(
    store: ArtifactStore,
    key: str,
    document: BaseModel,
    *,
    if_match: ETag | None = None,
    if_none_match: bool = False,
) -> ETag:
    """Write ``document`` to ``key``, with the store's conditions, and return its ETag."""
    data = BytesIO(document.model_dump_json(indent=2).encode())
    return store.put(key, data, if_match=if_match, if_none_match=if_none_match)


def get_document[M: BaseModel](
    store: ArtifactStore, key: str, model: type[M], *, if_none_match: ETag | None = None
) -> tuple[M, ETag]:
    """The ``model`` document at ``key`` and its ETag; ``ObjectNotFoundError`` if missing, and
    ``NotModifiedError`` if it still has the ETag ``if_none_match``."""
    body, etag = store.get(key, if_none_match=if_none_match)
    return model.model_validate_json(body.read()), etag


def find_document[M: BaseModel](store: ArtifactStore, key: str, model: type[M]) -> M | None:
    """The ``model`` document at ``key``, or ``None`` if there is none."""
    try:
        return get_document(store, key, model)[0]
    except ObjectNotFoundError:
        return None
