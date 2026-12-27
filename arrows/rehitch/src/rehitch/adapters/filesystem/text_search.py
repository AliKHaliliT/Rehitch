import sqlite3
from collections.abc import Iterable, Sequence
from compression import zstd
from contextlib import closing
from pathlib import Path

from rehitch.domain.exceptions import CorruptSessionError

_CHUNK_BYTES = 4_194_304


def find_in_files(paths: Iterable[Path], names: Sequence[str]) -> set[str]:

    """

    Find which names occur in the bytes of some files.


    Parameters
    ----------
    paths : Iterable[Path]
        Files to read, `.zst` ones unpacked. One that is gone by now is passed over.
    names : Sequence[str]
        Plain names to look for.


    Returns
    -------
    found : set[str]
        Names that occur in at least one file.


    Raises
    ------
    CorruptSessionError
        When a file cannot be read, because it could hold any of the names.

    """

    wanted = {name: name.encode("utf-8") for name in names}
    overlap = max((len(raw) for raw in wanted.values()), default=1) - 1
    found: set[str] = set()
    for path in paths:
        if not wanted:
            break
        try:
            with zstd.open(path, "rb") if path.suffix == ".zst" else path.open("rb") as handle:
                tail = b""
                while chunk := handle.read(_CHUNK_BYTES):
                    window = tail + chunk
                    for name in [name for name, raw in wanted.items() if raw in window]:
                        found.add(name)
                        del wanted[name]
                    tail = window[-overlap:] if overlap else b""
        except FileNotFoundError:
            continue
        except (OSError, EOFError, zstd.ZstdError) as exc:
            raise CorruptSessionError(f"Cannot search {path}: {exc}") from exc
    return found


def find_in_database(path: Path, names: Sequence[str]) -> set[str]:

    """

    Find which names occur in any table of an SQLite database, which is opened read-only.


    Parameters
    ----------
    path : Path
        Database to search. One that does not exist holds nothing.
    names : Sequence[str]
        Plain names to look for.


    Returns
    -------
    found : set[str]
        Names that occur in at least one row.


    Raises
    ------
    CorruptSessionError
        When the database cannot be read, because it could hold any of the names.

    """

    if not path.is_file():
        return set()
    found: set[str] = set()
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)) as conn:
            tables = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND sql NOT LIKE 'CREATE VIRTUAL%'")
            for (table,) in tables.fetchall():
                quoted = _quote(table)
                columns = [_quote(row[1]) for row in conn.execute(f"PRAGMA table_info({quoted})")]
                test = " OR ".join(f"instr(CAST({column} AS BLOB), ?) > 0" for column in columns)
                for name in [name for name in names if name not in found]:
                    values = [name.encode("utf-8")] * len(columns)
                    if conn.execute(f"SELECT 1 FROM {quoted} WHERE {test} LIMIT 1", values).fetchone():  # noqa: S608  # quoted names from the schema
                        found.add(name)
    except sqlite3.Error as exc:
        raise CorruptSessionError(f"Cannot search {path}: {exc}") from exc
    return found


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'
