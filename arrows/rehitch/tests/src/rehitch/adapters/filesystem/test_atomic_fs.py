from pathlib import Path

import pytest

from rehitch.adapters.filesystem import FileTransactionJournal
from rehitch.domain.exceptions import TargetConflictError


def test_atomic_journal_commit_and_rollback(tmp_path: Path) -> None:
    archives = tmp_path / "archives"
    target = tmp_path / "sessions" / "out.json"
    existing = tmp_path / "MEMORY.md"
    existing.write_bytes(b"original-bytes")

    journal = FileTransactionJournal(archives)
    cleaned: list[str] = []
    journal.register_cleanup(lambda: cleaned.append("ran"))
    journal.write_bytes_exclusive(str(target), b"new-bytes")
    journal.replace_bytes_with_backup(str(existing), b"overwritten")
    archive = journal.write_archive("s1-overflow.md", "# Archive")

    assert target.exists()
    assert existing.read_bytes() == b"overwritten"
    assert Path(archive).exists()

    journal.rollback()
    assert cleaned == ["ran"]
    assert not target.exists()
    assert not Path(archive).exists()
    assert existing.read_bytes() == b"original-bytes"
    assert list(tmp_path.glob("*.rehitch-bak-*")) == []


def test_exclusive_write_conflict_and_commit_cleans_backups(tmp_path: Path) -> None:
    existing = tmp_path / "item.txt"
    existing.write_bytes(b"v1")

    journal = FileTransactionJournal(tmp_path / "archives")
    with pytest.raises(TargetConflictError):
        journal.write_bytes_exclusive(str(existing), b"v2")

    journal.replace_bytes_with_backup(str(existing), b"v2")
    journal.commit()
    assert existing.read_bytes() == b"v2"
    assert list(tmp_path.glob("*.rehitch-bak-*")) == []
