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


def test_jsonl_handles_unicode_line_separators_and_utf8_bom(tmp_path: Path) -> None:
    from rehitch.adapters.filesystem import (
        MAX_RECORD_BYTES,
        MAX_RECORDS,
        MAX_SOURCE_BYTES,
        read_bounded_jsonl,
        write_jsonl_atomic,
    )

    assert MAX_SOURCE_BYTES == 268_435_456
    assert MAX_RECORD_BYTES == 67_108_864
    assert MAX_RECORDS == 100_000

    journal = FileTransactionJournal(tmp_path / "archives")
    jsonl_path = tmp_path / "sep.jsonl"
    payload = [{"text": "line1\u2028line2\u2029line3"}]
    write_jsonl_atomic(jsonl_path, payload, journal)
    journal.commit()

    records, _ = read_bounded_jsonl(jsonl_path)
    assert records == payload

    bom_path = tmp_path / "bom.jsonl"
    bom_path.write_bytes(b'\xef\xbb\xbf{"ok": true}\r\n')
    bom_records, _ = read_bounded_jsonl(bom_path)
    assert bom_records == [{"ok": True}]


def test_atomic_fs_rejects_symlinks_preserves_mode_and_sanitizes_archive_name(tmp_path: Path) -> None:
    import os
    import stat

    from rehitch.domain.exceptions import CorruptSessionError

    journal = FileTransactionJournal(tmp_path / "archives")
    dangling = tmp_path / "dangling.json"
    try:
        dangling.symlink_to(tmp_path / "missing_target.json")
    except OSError:
        pytest.skip("symlinks unavailable on this platform")

    with pytest.raises(TargetConflictError):
        journal.write_bytes_exclusive(str(dangling), b"payload")
    with pytest.raises(CorruptSessionError):
        journal.replace_bytes_with_backup(str(dangling), b"payload")

    archive = journal.write_archive("bad:id/with*chars?.md", "# Safe")
    assert Path(archive).is_absolute()
    assert Path(archive).is_file()
    assert ":" not in Path(archive).name

    if os.name != "nt":
        existing = tmp_path / "keep_mode.md"
        existing.write_bytes(b"v1")
        os.chmod(existing, 0o644)
        journal.replace_bytes_with_backup(str(existing), b"v2")
        assert stat.S_IMODE(existing.stat().st_mode) == 0o644
        journal.rollback()
        assert stat.S_IMODE(existing.stat().st_mode) == 0o644
        assert existing.read_bytes() == b"v1"
    else:
        journal.rollback()
