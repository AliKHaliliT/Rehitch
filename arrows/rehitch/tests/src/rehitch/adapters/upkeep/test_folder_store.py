from pathlib import Path

import pytest

from rehitch.adapters.upkeep import FolderUpkeepStore
from rehitch.domain.exceptions import RehitchError
from rehitch.domain.schemas.upkeep import MoveRecord


def _move(name: str) -> MoveRecord:
    return MoveRecord(
        source_harness="claude", source_session_id=name, target_harness="codex", target_session_id="t",
        target_path="/t", fingerprint="f", moved_at="2026-12-26T00:00:00+00:00",
    )


def test_half_a_line_costs_that_line_alone(tmp_path: Path) -> None:
    store = FolderUpkeepStore(tmp_path)
    assert store.read_moves() == []
    store.record_move(_move("one"))
    with (tmp_path / "moves.jsonl").open("ab") as handle:
        handle.write(b'{"source_harness": "cl')
    store.record_move(_move("two"))
    assert [move.source_session_id for move in store.read_moves()] == ["one", "two"]


def test_store_deletes_and_names_files_in_its_own_folders_alone(tmp_path: Path) -> None:
    store = FolderUpkeepStore(tmp_path / "data")
    stranger = tmp_path / "notes.md"
    stranger.write_text("mine", encoding="utf-8")
    for path in (stranger, tmp_path / "data" / "backups" / ".." / ".." / "notes.md", tmp_path / "data" / "config.toml"):
        with pytest.raises(RehitchError):
            store.delete(str(path))
    assert stranger.is_file()
    with pytest.raises(RehitchError):
        store.backup_path("../out.rehitch")
