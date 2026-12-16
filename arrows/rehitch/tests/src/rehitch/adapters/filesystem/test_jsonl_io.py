from pathlib import Path

import pytest

from rehitch.adapters.filesystem import (
    FileTransactionJournal,
    read_bounded_bytes,
    read_bounded_jsonl,
    write_jsonl_atomic,
)
from rehitch.domain.exceptions import CorruptSessionError


def test_jsonl_round_trip_and_bound_guards(tmp_path: Path) -> None:
    target = tmp_path / "rollout.jsonl"
    journal = FileTransactionJournal(tmp_path / "archives")
    write_jsonl_atomic(target, [{"type": "user", "n": 1}, {"type": "assistant", "n": 2}], journal)
    journal.commit()

    records, digest = read_bounded_jsonl(target)
    assert len(digest) == 64
    assert records == [{"type": "user", "n": 1}, {"type": "assistant", "n": 2}]

    with pytest.raises(CorruptSessionError):
        read_bounded_jsonl(target, max_records=1)

    with pytest.raises(CorruptSessionError):
        read_bounded_jsonl(target, max_record_bytes=5)

    bad_json = tmp_path / "bad.jsonl"
    bad_json.write_text('["not_a_dict"]\n', encoding="utf-8")
    with pytest.raises(CorruptSessionError):
        read_bounded_jsonl(bad_json)

    link_path = tmp_path / "sym.db"
    symlink_created = True
    try:
        link_path.symlink_to(target)
    except OSError:
        symlink_created = False
    if symlink_created:
        with pytest.raises(CorruptSessionError):
            read_bounded_bytes(link_path, reject_symlink=True)
