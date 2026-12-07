from collections.abc import Callable
from typing import Protocol, runtime_checkable


@runtime_checkable
class ITransactionJournal(Protocol):

    """

    Port tracking created targets, backups, archives, and rollback cleanup callbacks.

    """

    def write_bytes_exclusive(self, path: str, data: bytes) -> None: ...

    def replace_bytes_with_backup(self, path: str, data: bytes) -> None: ...

    def write_archive(self, archive_name: str, content: str) -> str: ...

    def register_cleanup(self, callback: Callable[[], None]) -> None: ...

    def commit(self) -> None: ...

    def rollback(self) -> None: ...
