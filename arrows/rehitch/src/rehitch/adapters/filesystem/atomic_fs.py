import os
import re
import stat as stat_mod
import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path

from rehitch.core.logging import get_package_logger
from rehitch.domain.exceptions import CorruptSessionError, TargetConflictError
from rehitch.domain.interfaces import ITransactionJournal

_ILLEGAL_ARCHIVE_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _sanitize_archive_name(archive_name: str) -> str:
    base = Path(archive_name).name
    cleaned = _ILLEGAL_ARCHIVE_CHARS.sub("_", base).strip(" .")
    if not cleaned:
        return f"archive-{uuid.uuid4().hex[:8]}.md"
    return cleaned


class FileTransactionJournal(ITransactionJournal):

    """

    Cross-platform atomic filesystem journal supporting exclusive writes, backups, and rollback.


    Usage
    -----
    Stage every file write through one journal instance, then call `commit` once
    post-write verification passes or `rollback` on any exception.
    ```python
    from pathlib import Path
    from rehitch.adapters.filesystem import FileTransactionJournal

    journal = FileTransactionJournal(Path("archives"))
    journal.write_bytes_exclusive("out.jsonl", b"{}\n")
    journal.commit()
    ```

    """

    def __init__(self, archive_dir: Path) -> None:

        """

        Initialize an isolated filesystem transaction journal for one transfer.


        Parameters
        ----------
        archive_dir : Path
            Directory holding overflow Markdown archives created during fitting.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._archive_dir = archive_dir
        self._logger = get_package_logger("adapters.filesystem")
        self._created: list[Path] = []
        self._backups: list[tuple[Path, Path, int | None]] = []
        self._cleanups: list[Callable[[], None]] = []
        self._committed = False

    def _write_atomic(self, target: Path, data: bytes, mode: int | None = None) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=str(target.parent),
                prefix=".rehitch-tmp-",
                delete=False,
            ) as handle:
                tmp_path = Path(handle.name)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            if os.name != "nt":
                os.chmod(tmp_path, 0o600 if mode is None else mode)
            tmp_path.replace(target)
            tmp_path = None
        finally:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def write_bytes_exclusive(self, path: str, data: bytes) -> None:

        """

        Atomically write `data` to `path` only if `path` does not already exist.


        Parameters
        ----------
        path : str
            Destination file path to create exclusively.
        data : bytes
            Raw UTF-8 or binary bytes to write atomically.


        Returns
        -------
        None.


        Raises
        ------
        TargetConflictError
            When `path` already exists on disk or is a symbolic link.

        """

        target = Path(path)
        if target.exists() or target.is_symlink():
            raise TargetConflictError(f"Target path already exists: {path}")
        self._write_atomic(target, data)
        self._created.append(target)

    def replace_bytes_with_backup(self, path: str, data: bytes) -> None:

        """

        Atomically replace `path`, preserving a restorable backup and original file mode if it already exists.


        Parameters
        ----------
        path : str
            Destination file path to create or replace.
        data : bytes
            Replacement bytes written through temporary file staging.


        Returns
        -------
        None.


        Raises
        ------
        CorruptSessionError
            When `path` is a symbolic link rather than a regular file.

        """

        target = Path(path)
        if target.is_symlink():
            raise CorruptSessionError(f"Refusing to overwrite symlinked target path: {path}")
        orig_mode: int | None = None
        if target.exists():
            if os.name != "nt":
                orig_mode = stat_mod.S_IMODE(target.stat().st_mode)
            backup = target.with_name(f"{target.name}.rehitch-bak-{uuid.uuid4().hex[:8]}")
            self._write_atomic(backup, target.read_bytes(), mode=orig_mode)
            self._backups.append((backup, target, orig_mode))
        else:
            self._created.append(target)
        self._write_atomic(target, data, mode=orig_mode)

    def write_archive(self, archive_name: str, content: str) -> str:

        """

        Persist full overflow transcript Markdown in `archive_dir` under a rollback-safe path.


        Parameters
        ----------
        archive_name : str
            Suggested filename stem inside `archive_dir`.
        content : str
            Full UTF-8 archival Markdown body.


        Returns
        -------
        archive_path : str
            Absolute filesystem path of the written archival file.


        Raises
        ------
        None.

        """

        safe_name = _sanitize_archive_name(archive_name)
        candidate = self._archive_dir / safe_name
        if candidate.exists() or candidate.is_symlink():
            stem = candidate.stem
            suffix = candidate.suffix or ".md"
            candidate = self._archive_dir / f"{stem}-{uuid.uuid4().hex[:8]}{suffix}"
        self._write_atomic(candidate, content.encode("utf-8"))
        resolved = candidate.resolve()
        self._created.append(resolved)
        return str(resolved)

    def register_cleanup(self, callback: Callable[[], None]) -> None:

        """

        Register a rollback callback invoked if the transfer is aborted or rolled back.


        Parameters
        ----------
        callback : Callable[[], None]
            Zero-argument cleanup callable executed in LIFO order upon rollback.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._cleanups.append(callback)

    def commit(self) -> None:

        """

        Finalize the transaction by deleting temporary rollback backups.


        Parameters
        ----------
        None.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        for backup, _, _ in self._backups:
            try:
                backup.unlink(missing_ok=True)
            except OSError as exc:
                self._logger.warning("Failed to delete backup %s during commit: %s", backup, exc)
        self._backups.clear()
        self._created.clear()
        self._cleanups.clear()
        self._committed = True

    def rollback(self) -> None:

        """

        Revert all created targets, restore backups byte for byte, and invoke registered cleanups.


        Parameters
        ----------
        None.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        if self._committed:
            return
        for callback in reversed(self._cleanups):
            try:
                callback()
            except Exception as exc:
                self._logger.warning("Cleanup callback failed during rollback: %s", exc)
        for backup, target, orig_mode in reversed(self._backups):
            try:
                if backup.exists():
                    backup.replace(target)
                    if os.name != "nt" and orig_mode is not None:
                        os.chmod(target, orig_mode)
            except OSError as exc:
                self._logger.warning("Failed to restore backup %s -> %s: %s", backup, target, exc)
        for created in reversed(self._created):
            try:
                created.unlink(missing_ok=True)
            except OSError as exc:
                self._logger.warning("Failed to remove created path %s during rollback: %s", created, exc)
        self._backups.clear()
        self._created.clear()
        self._cleanups.clear()
