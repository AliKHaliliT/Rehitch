import sqlite3
from compression import zstd
from contextlib import closing
from pathlib import Path

import pytest

from rehitch.adapters.filesystem import find_in_database, find_in_files
from rehitch.domain.exceptions import CorruptSessionError


def test_name_is_found_across_two_reads_and_in_a_packed_file(tmp_path: Path) -> None:
    split = tmp_path / "split.jsonl"
    split.write_bytes(b"." * (4_194_304 - 3) + b"one-overflow.md")
    packed = tmp_path / "packed.jsonl.zst"
    packed.write_bytes(zstd.compress(b"see two-overflow.md"))
    names = ["one-overflow.md", "two-overflow.md", "three-overflow.md"]
    assert find_in_files([split, packed, tmp_path / "gone.jsonl"], names) == set(names[:2])


def test_name_is_found_in_text_and_in_a_long_blob_of_any_table(tmp_path: Path) -> None:
    path = tmp_path / "s.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript('CREATE TABLE a (x TEXT); CREATE TABLE "b c" (n INTEGER, "d e" BLOB);')
        conn.execute("INSERT INTO a VALUES ('see one-overflow.md')")
        conn.execute('INSERT INTO "b c" VALUES (1, ?)', (b"\0" * 9_000 + b"two-overflow.md",))
        conn.commit()
    names = ["one-overflow.md", "two-overflow.md", "three-overflow.md"]
    assert find_in_database(path, names) == set(names[:2])
    assert find_in_database(tmp_path / "none.db", names) == set()


def test_unreadable_file_stops_the_search(tmp_path: Path) -> None:
    broken = tmp_path / "broken.jsonl.zst"
    broken.write_bytes(b"not packed")
    with pytest.raises(CorruptSessionError):
        find_in_files([broken], ["a"])
    with pytest.raises(CorruptSessionError):
        find_in_database(broken, ["a"])
