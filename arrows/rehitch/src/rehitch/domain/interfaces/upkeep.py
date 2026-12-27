from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.upkeep import BackupRecord, MoveRecord, StoredFile


@runtime_checkable
class ICopyKeeper(Protocol):

    """

    Port looking after the sessions Rehitch put into one harness's store.

    """

    def harness_id(self) -> HarnessId: ...

    def holds(self, path: str) -> bool: ...

    def explain_use(self, session_id: str, path: str) -> str | None: ...

    def remove_session(self, session_id: str, path: str) -> None: ...

    def find_mentions(self, names: Sequence[str]) -> set[str]: ...


@runtime_checkable
class IUpkeepStore(Protocol):

    """

    Port over Rehitch's own records of moves and backups, and the files they name.

    """

    def record_move(self, move: MoveRecord) -> None: ...

    def read_moves(self) -> list[MoveRecord]: ...

    def backup_path(self, file_name: str) -> str: ...

    def record_backup(self, backup: BackupRecord) -> None: ...

    def read_backups(self) -> list[tuple[BackupRecord, StoredFile]]: ...

    def list_archives(self) -> list[StoredFile]: ...

    def find_mentions(self, names: Sequence[str]) -> set[str]: ...

    def delete(self, path: str) -> None: ...
