import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import ITransactionJournal

MAX_SOURCE_BYTES = 268_435_456
MAX_RECORD_BYTES = 67_108_864
MAX_RECORDS = 100_000


def read_bounded_bytes(
    path: Path,
    max_source_bytes: int = MAX_SOURCE_BYTES,
    reject_symlink: bool = False,
) -> tuple[bytes, str]:

    """

    Read raw bytes and SHA-256 hex digest from `path` after enforcing size and symlink bounds.


    Parameters
    ----------
    path : Path
        Filesystem path to inspect and read.
    max_source_bytes : int
        Maximum permitted byte length for the file.
    reject_symlink : bool
        When true, refuse symbolic links (enforced for SQLite databases).


    Returns
    -------
    content : tuple[bytes, str]
        Raw file bytes and lowercase SHA-256 hex digest.


    Raises
    ------
    CorruptSessionError
        When the file is missing, unreadable, a forbidden symlink, or exceeds `max_source_bytes`.

    """

    if reject_symlink and path.is_symlink():
        raise CorruptSessionError(f"Refusing symlinked session store: {path}")
    if not path.exists() or not path.is_file():
        raise CorruptSessionError(f"Session source file is missing or not a file: {path}")
    try:
        size = path.stat().st_size
        if size > max_source_bytes:
            raise CorruptSessionError(
                f"Source file exceeds maximum size ({size} > {max_source_bytes}): {path}"
            )
        with path.open("rb") as handle:
            raw = handle.read(max_source_bytes + 1)
    except OSError as exc:
        raise CorruptSessionError(f"Unable to read session source file {path}: {exc}") from exc
    if len(raw) > max_source_bytes:
        raise CorruptSessionError(
            f"Source file grew beyond maximum size ({max_source_bytes}): {path}"
        )
    return raw, hashlib.sha256(raw).hexdigest()


def read_bounded_jsonl(
    path: Path,
    max_source_bytes: int = MAX_SOURCE_BYTES,
    max_record_bytes: int = MAX_RECORD_BYTES,
    max_records: int = MAX_RECORDS,
) -> tuple[list[dict[str, object]], str]:

    """

    Decode UTF-8 JSON-Lines objects from `path` while enforcing file, line, and record bounds.


    Parameters
    ----------
    path : Path
        Path to a newline-delimited JSON transcript file.
    max_source_bytes : int
        Maximum permitted byte size for the whole transcript.
    max_record_bytes : int
        Maximum UTF-8 byte length permitted for any single line.
    max_records : int
        Maximum number of JSON records parsed from one transcript.


    Returns
    -------
    parsed : tuple[list[dict[str, object]], str]
        Ordered JSON objects and file SHA-256 hex digest.


    Raises
    ------
    CorruptSessionError
        When UTF-8 decoding, JSON object validation, or size/record limits fail.

    """

    raw, digest = read_bounded_bytes(path, max_source_bytes=max_source_bytes)
    try:
        text = raw.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise CorruptSessionError(f"Invalid UTF-8 bytes in JSONL transcript: {path}") from exc

    records: list[dict[str, object]] = []
    for line_no, raw_line in enumerate(text.split("\n"), 1):
        line = raw_line[:-1] if raw_line.endswith("\r") else raw_line
        stripped = line.strip()
        if not stripped:
            continue
        if len(line.encode("utf-8")) > max_record_bytes:
            raise CorruptSessionError(
                f"Record at line {line_no} in {path} exceeds {max_record_bytes} bytes."
            )
        if len(records) >= max_records:
            raise CorruptSessionError(
                f"Record count in {path} exceeds {max_records} maximum records."
            )
        try:
            loaded = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise CorruptSessionError(
                f"Malformed JSON at line {line_no} in {path}: {exc}"
            ) from exc
        if not isinstance(loaded, dict):
            raise CorruptSessionError(
                f"Expected JSON object at line {line_no} in {path}, got {type(loaded).__name__}."
            )
        records.append(cast(dict[str, object], loaded))
    return records, digest


def write_jsonl_atomic(
    path: Path,
    records: Sequence[Mapping[str, object]],
    journal: ITransactionJournal,
) -> None:

    """

    Serialize mappings as newline-delimited UTF-8 JSON and write atomically via `journal`.


    Parameters
    ----------
    path : Path
        Target JSONL output path registered for exclusive creation.
    records : Sequence[Mapping[str, object]]
        Ordered record mappings serialized one JSON object per line.
    journal : ITransactionJournal
        Transaction journal performing atomic exclusive staging and rollback registration.


    Returns
    -------
    None.


    Raises
    ------
    None.

    """

    lines = [
        json.dumps(dict(rec), ensure_ascii=False, separators=(",", ":"))
        for rec in records
    ]
    payload = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")
    journal.write_bytes_exclusive(str(path), payload)
