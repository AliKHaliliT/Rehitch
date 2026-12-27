from pathlib import Path

from rehitch.adapters.filesystem import is_file_open


def test_file_counts_as_open_while_a_program_holds_it(tmp_path: Path) -> None:
    path = tmp_path / "a.db"
    assert not is_file_open(path)
    path.write_bytes(b"a")
    with path.open("rb"):
        assert is_file_open(path)
    assert not is_file_open(path)
