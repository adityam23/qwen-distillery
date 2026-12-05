"""Append-only logs of small JSON entries in the store, used for events and the ledger."""

import secrets
from io import BytesIO

from pydantic import BaseModel

from distillery.core.api.store import ArtifactStore
from distillery.core.clock import Clock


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
        self._store.put(key, BytesIO(entry.model_dump_json().encode()), if_none_match=True)
        return key

    def read(self) -> list[T]:
        """Every entry, in key order."""
        return [entry for _, entry in self.entries()]

    def list_keys(self) -> list[str]:
        """The key of every entry, in key order."""
        return [info.key for info in self._store.list(self._prefix)]

    def get(self, key: str) -> T:
        body, _ = self._store.get(key)
        return self._model.model_validate_json(body.read())

    def entries(self) -> list[tuple[str, T]]:
        """Every entry with its key, in key order."""
        return [(key, self.get(key)) for key in self.list_keys()]
