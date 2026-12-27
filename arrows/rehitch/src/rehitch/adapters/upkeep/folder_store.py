import os
import zipfile
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ValidationError

from rehitch.adapters.filesystem import find_in_files, is_safe_file_name
from rehitch.domain.exceptions import CorruptSessionError, RehitchError
from rehitch.domain.interfaces import IUpkeepStore
from rehitch.domain.schemas.bundles import CANONICAL_ENTRY_NAME
from rehitch.domain.schemas.upkeep import BackupRecord, MoveRecord, StoredFile


def _describe(kind: Literal["backup", "archive"], path: Path, made_at: str | None = None) -> StoredFile:
    info = path.stat()
    written = datetime.fromtimestamp(info.st_mtime, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    return StoredFile(kind=kind, path=str(path), byte_size=info.st_size, made_at=made_at or written)


def _append_line(path: Path, record: BaseModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab+") as handle:
        end = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, end - 1))
        # A crash can leave half a line, which must not swallow the next one.
        start = b"" if handle.read(1) in {b"", b"\n"} else b"\n"
        handle.write(start + record.model_dump_json().encode("utf-8") + b"\n")


def _read_lines[RecordT: BaseModel](path: Path, model: type[RecordT]) -> Iterator[RecordT]:
    if not path.is_file():
        return
    for line in path.read_bytes().splitlines():
        try:
            yield model.model_validate_json(line)
        except ValidationError:
            continue


class FolderUpkeepStore(IUpkeepStore):

    """

    Records of moves and backups as lines of JSON in Rehitch's data folder.

    The records only ever grow, and an entry whose file is gone counts for nothing.

    """

    def __init__(self, data_dir: Path) -> None:

        """

        Bind the folder. Nothing is created before there is something to keep.


        Parameters
        ----------
        data_dir : Path
            Rehitch's own data folder.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._moves = data_dir / "moves.jsonl"
        self._backups = data_dir / "backups"
        self._backup_list = self._backups / "backups.jsonl"
        self._archives = data_dir / "archives"

    def record_move(self, move: MoveRecord) -> None:

        """

        Add a finished transfer to the record.


        Parameters
        ----------
        move : MoveRecord
            Transfer to remember.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        _append_line(self._moves, move)

    def read_moves(self) -> list[MoveRecord]:

        """

        Read the finished transfers, oldest first.


        Parameters
        ----------
        None.


        Returns
        -------
        moves : list[MoveRecord]
            Transfers on record, without lines that are damaged.


        Raises
        ------
        None.

        """

        return list(_read_lines(self._moves, MoveRecord))

    def backup_path(self, file_name: str) -> str:

        """

        Say where a backup of this name goes.


        Parameters
        ----------
        file_name : str
            Plain file name.


        Returns
        -------
        path : str
            Path in the backup folder.


        Raises
        ------
        RehitchError
            When the name could lead out of the folder.

        """

        if not is_safe_file_name(file_name):
            raise RehitchError(f"Unsafe backup name: {file_name}")
        return str(self._backups / file_name)

    def record_backup(self, backup: BackupRecord) -> None:

        """

        Add a backup to the record.


        Parameters
        ----------
        backup : BackupRecord
            Backup that was written.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        _append_line(self._backup_list, backup)

    def read_backups(self) -> list[tuple[BackupRecord, StoredFile]]:

        """

        Read the backups that are on record and still there, oldest first.


        Parameters
        ----------
        None.


        Returns
        -------
        backups : list[tuple[BackupRecord, StoredFile]]
            Each record with its file.


        Raises
        ------
        None.

        """

        backups: list[tuple[BackupRecord, StoredFile]] = []
        for record in _read_lines(self._backup_list, BackupRecord):
            path = self._backups / record.file_name
            if is_safe_file_name(record.file_name) and path.is_file() and not path.is_symlink():
                backups.append((record, _describe("backup", path, record.made_at)))
        return backups

    def list_archives(self) -> list[StoredFile]:

        """

        List the overflow archives that transfers wrote.


        Parameters
        ----------
        None.


        Returns
        -------
        archives : list[StoredFile]
            Archives in the order of their names.


        Raises
        ------
        None.

        """

        files = sorted(self._archives.glob("*-overflow*.md"))
        return [_describe("archive", file) for file in files if file.is_file() and not file.is_symlink()]

    def find_mentions(self, names: Sequence[str]) -> set[str]:

        """

        Find which file names the backups and the archives mention.


        Parameters
        ----------
        names : Sequence[str]
            File names to look for.


        Returns
        -------
        found : set[str]
            Names that at least one of the files mentions.


        Raises
        ------
        CorruptSessionError
            When a backup cannot be read, because it could hold any of the names.

        """

        found = find_in_files(self._archives.glob("*.md"), names)
        for bundle in self._backups.glob("*.rehitch"):
            try:
                with zipfile.ZipFile(bundle) as archive:
                    text = archive.read(CANONICAL_ENTRY_NAME)
            except (OSError, KeyError, zipfile.BadZipFile) as exc:
                raise CorruptSessionError(f"Cannot search {bundle}: {exc}") from exc
            found |= {name for name in names if name.encode("utf-8") in text}
        return found

    def delete(self, path: str) -> None:

        """

        Delete one backup or archive.


        Parameters
        ----------
        path : str
            File that a listing of this store named.


        Returns
        -------
        None.


        Raises
        ------
        RehitchError
            When the file is not directly in one of the two folders.

        """

        file = Path(path)
        if file.parent not in {self._backups, self._archives} or not is_safe_file_name(file.name):
            raise RehitchError(f"Refusing to delete a file outside Rehitch's own folders: {path}")
        file.unlink(missing_ok=True)
