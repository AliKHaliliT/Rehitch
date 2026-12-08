import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import path_to_file_uri
from rehitch.adapters.harnesses.antigravity.proto_wire import (
    WIRE_32BIT,
    WIRE_64BIT,
    WIRE_BYTES,
    WIRE_VARINT,
    decode_fields,
    field_32bit,
    field_64bit,
    field_bytes,
    field_text,
    field_varint,
    first_text,
)
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import ITransactionJournal

PROJECT_ID = "antigravity-cli"

_SUMMARY_DDL = """
CREATE TABLE IF NOT EXISTS conversation_summaries (
    conversation_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    preview TEXT NOT NULL DEFAULT '',
    step_count INTEGER NOT NULL DEFAULT 0,
    last_modified_time TEXT NOT NULL DEFAULT '',
    workspace_uris TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    project_id TEXT NOT NULL DEFAULT '',
    agent_name TEXT NOT NULL DEFAULT '',
    parent_conversation_id TEXT NOT NULL DEFAULT '',
    nesting_depth INTEGER NOT NULL DEFAULT 0,
    battle_id TEXT NOT NULL DEFAULT '',
    winning_conversation_id TEXT NOT NULL DEFAULT '',
    not_fully_idle INTEGER NOT NULL DEFAULT 0,
    killed INTEGER NOT NULL DEFAULT 0,
    last_user_input_time TEXT NOT NULL DEFAULT '',
    last_user_input_step_index INTEGER NOT NULL DEFAULT 0,
    app_data_dir TEXT NOT NULL DEFAULT ''
);
"""


def _format_summary_timestamp(timestamp: str | None) -> str:
    if timestamp:
        try:
            parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        except ValueError:
            pass
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _snapshot_existing_summary_db(existing_db: Path, work_db: Path) -> None:
    for suffix in ("-wal", "-shm"):
        side = existing_db.with_name(existing_db.name + suffix)
        if side.is_symlink():
            raise CorruptSessionError(f"Refusing symlinked summary DB sidecar: {side}")
    ro_uri = f"{existing_db.resolve().as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(ro_uri, uri=True, timeout=5)) as src:
            with closing(sqlite3.connect(str(work_db), timeout=5)) as dst:
                src.backup(dst)
    except sqlite3.Error as exc:
        raise CorruptSessionError(f"Unreadable summary DB {existing_db}: {exc}") from exc


def _build_updated_summary_db_bytes(
    existing_db: Path,
    values_map: dict[str, object],
) -> bytes:
    if existing_db.is_symlink():
        raise CorruptSessionError(f"Refusing symlinked summary DB: {existing_db}")

    with tempfile.TemporaryDirectory(prefix="rehitch-agy-sum-") as tmp_dir:
        work_db = Path(tmp_dir) / "conversation_summaries.db"
        if existing_db.is_file():
            _snapshot_existing_summary_db(existing_db, work_db)

        try:
            with closing(sqlite3.connect(str(work_db), timeout=5)) as conn:
                conn.isolation_level = None
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.execute("PRAGMA journal_mode=DELETE")
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(_SUMMARY_DDL)
                cols_info = conn.execute("PRAGMA table_info('conversation_summaries')").fetchall()
                present_cols = [str(row[1]) for row in cols_info if str(row[1]) in values_map]
                if "conversation_id" not in present_cols:
                    conn.execute("ROLLBACK")
                    raise CorruptSessionError(f"Unsupported conversation_summaries schema: {existing_db}")
                placeholders = ", ".join("?" for _ in present_cols)
                col_names = ", ".join(present_cols)
                row_vals = [values_map[col] for col in present_cols]
                conn.execute(
                    f"INSERT OR REPLACE INTO conversation_summaries ({col_names}) VALUES ({placeholders})",  # noqa: S608  # validated static column names
                    row_vals,
                )
                conn.execute("COMMIT")
        except sqlite3.Error as exc:
            raise CorruptSessionError(f"Failed updating summary DB {existing_db}: {exc}") from exc
        return work_db.read_bytes()


def _stage_wal_sidecar_removal(summary_db: Path, journal: ITransactionJournal) -> None:
    for suffix in ("-wal", "-shm"):
        side = summary_db.with_name(summary_db.name + suffix)
        if side.is_symlink():
            raise CorruptSessionError(f"Refusing symlinked summary DB sidecar: {side}")
        if not side.is_file():
            continue
        saved_bytes = side.read_bytes()
        side.unlink(missing_ok=True)

        def _restore_sidecar(dst: Path = side, payload: bytes = saved_bytes) -> None:
            dst.write_bytes(payload)

        journal.register_cleanup(_restore_sidecar)


def _reencode_raw_field(field_number: int, wire_type: int, value: int | bytes) -> bytes:
    if wire_type == WIRE_VARINT and isinstance(value, int):
        return field_varint(field_number, value)
    if wire_type == WIRE_BYTES and isinstance(value, bytes):
        return field_bytes(field_number, value)
    if wire_type == WIRE_64BIT and isinstance(value, bytes):
        return field_64bit(field_number, value)
    if wire_type == WIRE_32BIT and isinstance(value, bytes):
        return field_32bit(field_number, value)
    return b""


def _build_updated_summary_cache_bytes(
    pb_path: Path,
    target_session_id: str,
    title: str,
    step_count: int,
) -> bytes:
    if pb_path.is_symlink():
        raise CorruptSessionError(f"Refusing symlinked jetbox summary cache: {pb_path}")
    kept_chunks: list[bytes] = []
    if pb_path.is_file():
        existing_raw = pb_path.read_bytes()
        for field in decode_fields(existing_raw):
            if field.field_number == 1 and field.wire_type == WIRE_BYTES and isinstance(field.value, bytes):
                entry_fields = decode_fields(field.value)
                entry_id = first_text(entry_fields, 1)
                if entry_id == target_session_id:
                    continue
                kept_chunks.append(field_bytes(1, field.value))
            else:
                kept_chunks.append(_reencode_raw_field(field.field_number, field.wire_type, field.value))

    summary_proto = field_text(1, title) + field_varint(4, step_count)
    new_entry = field_bytes(1, field_text(1, target_session_id) + field_bytes(2, summary_proto))
    kept_chunks.append(new_entry)
    return b"".join(kept_chunks)


def install_antigravity_database(
    antigravity_cli_home: Path,
    target_session_id: str,
    db_bytes: bytes,
    title: str,
    preview: str,
    step_count: int,
    last_user_input_idx: int,
    effective_cwd: str,
    timestamp: str | None,
    journal: ITransactionJournal,
) -> tuple[str, list[str]]:

    """

    Atomically install conversation SQLite DB, summary row, and jetbox protobuf summary cache.


    Parameters
    ----------
    antigravity_cli_home : Path
        Antigravity CLI root (`~/.gemini/antigravity-cli`).
    target_session_id : str
        Newly allocated target conversation UUID.
    db_bytes : bytes
        Serialized 7-table Antigravity conversation SQLite DB bytes.
    title : str
        Session title recorded in `conversation_summaries` and `jetbox_summaries_proto.pb`.
    preview : str
        Initial prompt preview text trimmed for the summary index.
    step_count : int
        Total `steps` rows in `db_bytes`.
    last_user_input_idx : int
        Step index of the last user input step.
    effective_cwd : str
        Effective workspace directory encoded into `file://` workspace URIs.
    timestamp : str | None
        Timestamp recorded for last modification and user input time.
    journal : ITransactionJournal
        Atomic journal registering rollback backups and newly created files.


    Returns
    -------
    installed : tuple[str, list[str]]
        Primary conversation `.db` path and list of modified/created store sidecars.


    Raises
    ------
    None.

    """

    conv_path = antigravity_cli_home / "conversations" / f"{target_session_id}.db"
    journal.write_bytes_exclusive(str(conv_path), db_bytes)
    sidecars: list[str] = []

    formatted_ts = _format_summary_timestamp(timestamp)
    workspace_json = json.dumps(
        [path_to_file_uri(effective_cwd)],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    values_map: dict[str, object] = {
        "conversation_id": target_session_id,
        "title": title[:4_096],
        "preview": preview[:16_384],
        "step_count": step_count,
        "last_modified_time": formatted_ts,
        "workspace_uris": workspace_json,
        "status": "",
        "source": "antigravity-cli",
        "project_id": PROJECT_ID,
        "agent_name": "",
        "parent_conversation_id": "",
        "nesting_depth": 0,
        "battle_id": "",
        "winning_conversation_id": "",
        "not_fully_idle": 0,
        "killed": 0,
        "last_user_input_time": formatted_ts,
        "last_user_input_step_index": last_user_input_idx,
        "app_data_dir": "antigravity-cli",
    }

    summary_db = antigravity_cli_home / "conversation_summaries.db"
    updated_summary_bytes = _build_updated_summary_db_bytes(summary_db, values_map)
    if summary_db.exists():
        _stage_wal_sidecar_removal(summary_db, journal)
        journal.replace_bytes_with_backup(str(summary_db), updated_summary_bytes)
    else:
        journal.write_bytes_exclusive(str(summary_db), updated_summary_bytes)
    sidecars.append(str(summary_db))

    pb_path = antigravity_cli_home / "jetbox_summaries_proto.pb"
    pb_bytes = _build_updated_summary_cache_bytes(
        pb_path=pb_path,
        target_session_id=target_session_id,
        title=title[:4_096],
        step_count=step_count,
    )
    if pb_path.exists():
        journal.replace_bytes_with_backup(str(pb_path), pb_bytes)
    else:
        journal.write_bytes_exclusive(str(pb_path), pb_bytes)
    sidecars.append(str(pb_path))

    return str(conv_path), sidecars
