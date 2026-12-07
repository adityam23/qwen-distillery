"""Logs of small JSON entries in the store, each written once, such as the ledger."""

from pydantic import BaseModel

from distillery.core.api.store import ArtifactStore, PreconditionFailedError
from distillery.core.run.documents import get_document, put_document


class AppendLog[T: BaseModel]:
    """Each entry is its own object, ``<prefix><name>.json``, created with if-none-match, so
    writers never overwrite each other and a writer that repeats itself records an entry once.
    Entries never change, so a reader reads each one once."""

    def __init__(self, store: ArtifactStore, prefix: str, model: type[T]) -> None:
        if not prefix.endswith("/"):
            raise ValueError("prefix must end with '/'")
        self._store = store
        self._prefix = prefix
        self._model = model
        self._seen: dict[str, T] = {}

    def append(self, name: str, entry: T) -> bool:
        """Write ``entry`` as ``name``. ``False`` if an entry of that name exists already."""
        try:
            put_document(self._store, f"{self._prefix}{name}.json", entry, if_none_match=True)
        except PreconditionFailedError:
            return False
        return True

    def read(self) -> list[T]:
        """Every entry, in key order."""
        entries: list[T] = []
        for info in self._store.list(self._prefix):
            if info.key not in self._seen:
                self._seen[info.key] = get_document(self._store, info.key, self._model)[0]
            entries.append(self._seen[info.key])
        return entries
