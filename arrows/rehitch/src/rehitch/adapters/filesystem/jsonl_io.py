import codecs
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from rehitch.core.json_text import load_json
from rehitch.core.logging import get_package_logger
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import ITransactionJournal

MAX_SOURCE_BYTES = 268_435_456
MAX_RECORD_BYTES = 67_108_864
MAX_RECORDS = 100_000

logger = get_package_logger("adapters.filesystem")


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
            # A read reserves what it asks for, so asking for the limit would take that much for every small file.
            raw = handle.read(size + 1)
            if len(raw) > size:
                raw += handle.read(max_source_bytes + 1 - len(raw))
    except OSError as exc:
        raise CorruptSessionError(f"Unable to read session source file {path}: {exc}") from exc
    if len(raw) > max_source_bytes:
        raise CorruptSessionError(
            f"Source file grew beyond maximum size ({max_source_bytes}): {path}"
        )
    return raw, hashlib.sha256(raw).hexdigest()


def parse_jsonl_records(
    raw: bytes,
    source: str,
    max_record_bytes: int | None = None,
    max_records: int | None = None,
) -> list[dict[str, object]]:

    """

    Turn JSON-Lines bytes into records, dropping only a final line that a crash cut off.


    Parameters
    ----------
    raw : bytes
        Whole transcript, with or without a leading UTF-8 byte-order mark.
    source : str
        Path or description naming the transcript in errors and log messages.
    max_record_bytes : int | None
        Maximum UTF-8 byte length permitted for any single line; unbounded when omitted.
    max_records : int | None
        Maximum number of JSON records parsed from one transcript; unbounded when omitted.


    Returns
    -------
    records : list[dict[str, object]]
        JSON objects in file order.


    Raises
    ------
    CorruptSessionError
        When a line is not UTF-8 JSON, a record is not a JSON object, or a limit is exceeded.


    Notes
    -----
    A harness appends one line per record, so an interrupted write leaves its damage after the last
    newline. A final line with no trailing newline that does not parse is therefore dropped, a tail
    of NUL bytes included, with a logged warning that names the line and never quotes it. A final
    line that parses is kept, and a malformed line that ends in a newline is refused wherever it is.

    """

    # Splitting before decoding keeps a character cut in half from spoiling any line but its own.
    lines = raw.removeprefix(codecs.BOM_UTF8).split(b"\n")
    records: list[dict[str, object]] = []
    for line_no, raw_line in enumerate(lines, 1):
        line = raw_line.removesuffix(b"\r")
        if max_record_bytes is not None and len(line) > max_record_bytes:
            raise CorruptSessionError(
                f"Record at line {line_no} in {source} exceeds {max_record_bytes} bytes."
            )
        try:
            text = line.decode("utf-8").strip()
            if not text:
                continue
            loaded = load_json(text)
        except ValueError as exc:
            if line_no < len(lines):
                raise CorruptSessionError(
                    f"Malformed JSON at line {line_no} in {source}: {exc}"
                ) from exc
            logger.warning("Dropped cut-off final line %d in %s", line_no, source)
            break
        if not isinstance(loaded, dict):
            raise CorruptSessionError(
                f"Expected JSON object at line {line_no} in {source}, got {type(loaded).__name__}."
            )
        if max_records is not None and len(records) >= max_records:
            raise CorruptSessionError(
                f"Record count in {source} exceeds {max_records} maximum records."
            )
        records.append(cast(dict[str, object], loaded))
    return records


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
    None.


    See Also
    --------
    parse_jsonl_records : Refuses malformed lines and drops a cut-off final one.

    """

    raw, digest = read_bounded_bytes(path, max_source_bytes=max_source_bytes)
    records = parse_jsonl_records(
        raw, str(path), max_record_bytes=max_record_bytes, max_records=max_records
    )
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
    # Only a path can still hold a lone surrogate, and in JSON the replacement is its exact escape.
    payload = ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8", "backslashreplace")
    journal.write_bytes_exclusive(str(path), payload)
