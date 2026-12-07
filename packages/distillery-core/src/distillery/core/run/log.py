"""Append-only logs of small JSON entries in the store, such as the ledger."""

import secrets

from pydantic import BaseModel

from distillery.core.api.clock import Clock
from distillery.core.api.store import ArtifactStore
from distillery.core.run.documents import get_document, put_document


class AppendLog[T: BaseModel]:
    """Each entry is its own object, ``<prefix><writer time>-<random id>.json``, created with
    if-none-match, so writers never overwrite each other. Reading returns entries in key order,
    which is time order only as far as the writers' clocks agree."""

    def __init__(self, store: ArtifactStore, prefix: str, model: type[T], clock: Clock) -> None:
        if not prefix.endswith("/"):
            raise ValueError("prefix must end with '/'")
        self._store = store
        self._prefix = prefix
        self._model = model
        self._clock = clock

    def append(self, entry: T) -> str:
        """Write ``entry`` and return its key."""
        key = f"{self._prefix}{self._clock():%Y%m%dT%H%M%S%fZ}-{secrets.token_hex(8)}.json"
        put_document(self._store, key, entry, if_none_match=True)
        return key

    def read(self) -> list[T]:
        """Every entry, in key order."""
        return [
            get_document(self._store, info.key, self._model)[0]
            for info in self._store.list(self._prefix)
        ]
