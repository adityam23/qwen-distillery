"""Keyring backends for tests: one held in memory, and one that cannot be reached."""

from keyring.backend import KeyringBackend
from keyring.errors import KeyringError, NoKeyringError


class MemoryKeyring(KeyringBackend):
    """A keyring whose items live in ``items``, keyed by service and username.

    keyring registers every backend class it sees. Priority 0 keeps these out of the backends
    ``keyring.get_keyring()`` chooses and chains, so they never stand in for the OS keyring.
    """

    priority = 0  # pyright: ignore[reportAssignmentType]

    def __init__(self) -> None:
        super().__init__()
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.items.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.items[service, username] = password

    def delete_password(self, service: str, username: str) -> None:
        del self.items[service, username]


class BrokenKeyring(MemoryKeyring):
    """A keyring that is not there, as in a container or a locked session."""

    def get_password(self, service: str, username: str) -> str | None:  # noqa: ARG002
        raise NoKeyringError("no backend")

    def set_password(self, service: str, username: str, password: str) -> None:  # noqa: ARG002
        raise KeyringError("locked")
