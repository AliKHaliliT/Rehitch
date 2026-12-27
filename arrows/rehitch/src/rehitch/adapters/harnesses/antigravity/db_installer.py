import json
import sqlite3
import tempfile
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import path_to_file_uri
from rehitch.adapters.harnesses.antigravity.domain_to_native import (
    PROJECT_ID,
    build_timestamp_proto,
    build_workspace_proto,
)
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

SUMMARY_DB_USER_VERSION = 3
SUMMARY_STATUS_IDLE = "CASCADE_RUN_STATUS_IDLE"

_SUMMARY_DDL = """
CREATE TABLE IF NOT EXISTS conversation_summaries (
    conversation_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    preview TEXT NOT NULL DEFAULT '',
    step_count INTEGER NOT NULL DEFAULT 0,
    last_modified_time DATETIME NOT NULL DEFAULT '',
    workspace_uris TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    project_id TEXT NOT NULL DEFAULT '',
    agent_name TEXT NOT NULL DEFAULT '',
    parent_conversation_id TEXT NOT NULL DEFAULT '',
    nesting_depth INTEGER NOT NULL DEFAULT 0,
    battle_id TEXT NOT NULL DEFAULT '',
    winning_conversation_id TEXT NOT NULL DEFAULT '',
    not_fully_idle NUMERIC NOT NULL DEFAULT false,
    killed NUMERIC NOT NULL DEFAULT false,
    last_user_input_time DATETIME NOT NULL DEFAULT '',
    last_user_input_step_index INTEGER NOT NULL DEFAULT -1,
    app_data_dir TEXT NOT NULL DEFAULT '',
    raw_summary BLOB,
    group_id TEXT NOT NULL DEFAULT ''
);
"""


def _format_summary_timestamp(timestamp: str | None) -> str:
    if timestamp:
        try:
            parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            dt = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
            return dt.strftime("%Y-%m-%d %H:%M:%S.%f+00:00")
        except ValueError:
            pass
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f+00:00")


def _build_raw_summary_proto(
    *,
    summary_text: str,
    step_count: int,
    modified_timestamp: str | None,
    created_timestamp: str | None,
    trajectory_id: str,
    ws_uri: str,
    git_branch: str | None,
    last_user_input_idx: int,
    meta_blob: bytes,
) -> bytes:
    return (
        field_text(1, summary_text[:4_096])
        + field_varint(2, max(0, step_count))
        + field_bytes(3, build_timestamp_proto(modified_timestamp))
        + field_text(4, trajectory_id)
        + field_varint(5, 1)
        + field_bytes(7, build_timestamp_proto(created_timestamp or modified_timestamp))
        + field_bytes(9, build_workspace_proto(ws_uri, git_branch))
        + field_bytes(10, build_timestamp_proto(modified_timestamp))
        + field_text(15, "")
        + field_varint(16, max(0, last_user_input_idx))
        + field_bytes(17, meta_blob)
        + field_varint(22, 4)
        + field_varint(28, 4)
    )


def _check_summary_symlinks(summary_db: Path) -> None:
    if summary_db.is_symlink():
        raise CorruptSessionError(f"Refusing symlinked summary DB: {summary_db}")
    for suffix in ("-wal", "-shm"):
        side = summary_db.with_name(summary_db.name + suffix)
        if side.is_symlink():
            raise CorruptSessionError(f"Refusing symlinked summary DB sidecar: {side}")


def _build_fresh_summary_db_bytes(values_map: dict[str, object]) -> bytes:
    with tempfile.TemporaryDirectory(prefix="rehitch-agy-sum-") as tmp_dir:
        work_db = Path(tmp_dir) / "conversation_summaries.db"
        try:
            with closing(sqlite3.connect(str(work_db), timeout=5)) as conn:
                conn.execute(f"PRAGMA user_version = {SUMMARY_DB_USER_VERSION}")
                conn.execute("PRAGMA journal_mode = WAL")
                conn.executescript(_SUMMARY_DDL)
                cols = list(values_map.keys())
                placeholders = ", ".join("?" for _ in cols)
                col_names = ", ".join(cols)
                conn.execute(
                    f"INSERT OR REPLACE INTO conversation_summaries ({col_names}) VALUES ({placeholders})",  # noqa: S608  # validated static column names
                    [values_map[c] for c in cols],
                )
                conn.commit()
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error as exc:
            raise CorruptSessionError(f"Failed creating summary DB: {exc}") from exc
        return work_db.read_bytes()


def _upsert_existing_summary_db(
    summary_db: Path,
    values_map: dict[str, object],
    target_session_id: str,
    journal: ITransactionJournal,
) -> None:
    _check_summary_symlinks(summary_db)
    previous_cols: list[str] = []
    previous_row: tuple[object, ...] | None = None
    try:
        # Antigravity owns this database, so its triggers and views have to work for the row written here.
        with closing(sqlite3.connect(str(summary_db), timeout=5.0)) as conn:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            cols_info = conn.execute("PRAGMA table_info('conversation_summaries')").fetchall()
            all_table_cols = [str(row[1]) for row in cols_info]
            present_cols = [col for col in all_table_cols if col in values_map]
            if "conversation_id" not in present_cols:
                conn.execute("ROLLBACK")
                raise CorruptSessionError(f"Unsupported conversation_summaries schema: {summary_db}")
            previous_cols = all_table_cols
            select_cols = ", ".join(previous_cols)
            previous_row = conn.execute(
                f"SELECT {select_cols} FROM conversation_summaries WHERE conversation_id = ?",  # noqa: S608  # columns from PRAGMA table_info
                (target_session_id,),
            ).fetchone()
            placeholders = ", ".join("?" for _ in present_cols)
            col_names = ", ".join(present_cols)
            conn.execute(
                f"INSERT OR REPLACE INTO conversation_summaries ({col_names}) VALUES ({placeholders})",  # noqa: S608  # validated static column names
                [values_map[col] for col in present_cols],
            )
            conn.execute("COMMIT")
    except sqlite3.Error as exc:
        raise CorruptSessionError(f"Failed updating summary DB {summary_db}: {exc}") from exc

    def _rollback_row(
        db_path: Path = summary_db,
        conv_id: str = target_session_id,
        saved_cols: list[str] = previous_cols,
        saved_row: tuple[object, ...] | None = previous_row,
    ) -> None:
        if not db_path.is_file() or db_path.is_symlink():
            return
        with closing(sqlite3.connect(str(db_path), timeout=5.0)) as conn:
            conn.isolation_level = None
            conn.execute("BEGIN IMMEDIATE")
            if saved_row is not None and saved_cols:
                col_str = ", ".join(saved_cols)
                ph_str = ", ".join("?" for _ in saved_cols)
                conn.execute(
                    f"INSERT OR REPLACE INTO conversation_summaries ({col_str}) VALUES ({ph_str})",  # noqa: S608  # columns from PRAGMA table_info
                    list(saved_row),
                )
            else:
                conn.execute(
                    "DELETE FROM conversation_summaries WHERE conversation_id = ?",
                    (conv_id,),
                )
            conn.execute("COMMIT")

    journal.register_cleanup(_rollback_row)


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


def _read_other_cache_entries(pb_path: Path, target_session_id: str) -> list[bytes]:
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
    return kept_chunks


def _build_updated_summary_cache_bytes(
    pb_path: Path,
    target_session_id: str,
    title: str,
    step_count: int,
) -> bytes:
    kept_chunks = _read_other_cache_entries(pb_path, target_session_id)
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
    *,
    trajectory_id: str = "",
    meta_blob: bytes = b"",
    created_timestamp: str | None = None,
    git_branch: str | None = None,
    parent_conversation_id: str = "",
    nesting_depth: int = 0,
    agent_name: str = "",
    status: str = SUMMARY_STATUS_IDLE,
    killed: bool = False,
) -> tuple[str, list[str]]:

    """

    Atomically install conversation SQLite DB, WAL-safe summary row, and jetbox summary cache.


    Parameters
    ----------
    antigravity_cli_home : Path
        Antigravity CLI root (`~/.gemini/antigravity-cli`).
    target_session_id : str
        Newly allocated target conversation UUID.
    db_bytes : bytes
        Serialized WAL-mode Antigravity conversation SQLite DB bytes.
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
        Atomic journal registering rollback callbacks, backups, and newly created files.
    trajectory_id : str
        Matching `trajectory_meta.trajectory_id` UUID encoded in `raw_summary` field 4.
    meta_blob : bytes
        Serialized `trajectory_metadata_blob` bytes embedded in `raw_summary` field 17.
    created_timestamp : str | None
        Optional session creation timestamp encoded in `raw_summary` field 7.
    git_branch : str | None
        Optional active git branch name encoded in `raw_summary` field 9.
    parent_conversation_id : str
        Conversation that started this one, empty for a session of its own.
    nesting_depth : int
        Distance from the session at the top, `0` for a session of its own.
    agent_name : str
        Name of the agent that ran a child conversation.
    status : str
        Run status recorded in the summary row.
    killed : bool
        Whether the run of a child conversation was killed.


    Returns
    -------
    installed : tuple[str, list[str]]
        Primary conversation `.db` path and list of modified/created store sidecars.


    Raises
    ------
    CorruptSessionError
        When an existing summary DB or protobuf cache fails validation or SQLite update fails.

    """

    pb_path = antigravity_cli_home / "jetbox_summaries_proto.pb"
    summary_db = antigravity_cli_home / "conversation_summaries.db"
    if pb_path.is_symlink() or summary_db.is_symlink():
        raise CorruptSessionError(f"Refusing symlinked Antigravity store file under {antigravity_cli_home}")

    pb_bytes = _build_updated_summary_cache_bytes(
        pb_path=pb_path,
        target_session_id=target_session_id,
        title=title[:4_096],
        step_count=step_count,
    )

    ws_uri = path_to_file_uri(effective_cwd)
    formatted_ts = _format_summary_timestamp(timestamp)
    workspace_json = json.dumps([ws_uri], ensure_ascii=False, separators=(",", ":"))
    raw_summary = _build_raw_summary_proto(
        summary_text=title or preview or target_session_id,
        step_count=step_count,
        modified_timestamp=timestamp,
        created_timestamp=created_timestamp,
        trajectory_id=trajectory_id or target_session_id,
        ws_uri=ws_uri,
        git_branch=git_branch,
        last_user_input_idx=last_user_input_idx,
        meta_blob=meta_blob,
    )
    values_map: dict[str, object] = {
        "conversation_id": target_session_id,
        "title": title[:4_096],
        "preview": preview[:16_384],
        "step_count": step_count,
        "last_modified_time": formatted_ts,
        "workspace_uris": workspace_json,
        "status": status,
        "source": "",
        "project_id": PROJECT_ID,
        "agent_name": agent_name,
        "parent_conversation_id": parent_conversation_id,
        "nesting_depth": nesting_depth,
        "battle_id": "",
        "winning_conversation_id": "",
        "not_fully_idle": 0,
        "killed": int(killed),
        "last_user_input_time": formatted_ts,
        "last_user_input_step_index": last_user_input_idx,
        "app_data_dir": "antigravity-cli",
        "raw_summary": raw_summary,
        "group_id": "",
    }

    conv_path = antigravity_cli_home / "conversations" / f"{target_session_id}.db"
    journal.write_bytes_exclusive(str(conv_path), db_bytes)

    def _remove_wal_files() -> None:
        # Reading the new database back creates them, and the journal only knows the database.
        for suffix in ("-wal", "-shm"):
            conv_path.with_name(conv_path.name + suffix).unlink(missing_ok=True)

    journal.register_cleanup(_remove_wal_files)
    sidecars: list[str] = []

    if summary_db.exists():
        _upsert_existing_summary_db(summary_db, values_map, target_session_id, journal)
    else:
        fresh_summary_bytes = _build_fresh_summary_db_bytes(values_map)
        journal.write_bytes_exclusive(str(summary_db), fresh_summary_bytes)
    sidecars.append(str(summary_db))

    if pb_path.exists():
        journal.replace_bytes_with_backup(str(pb_path), pb_bytes)
    else:
        journal.write_bytes_exclusive(str(pb_path), pb_bytes)
    sidecars.append(str(pb_path))

    return str(conv_path), sidecars


def forget_conversation(antigravity_cli_home: Path, session_id: str) -> None:

    """

    Take one conversation out of the summary database and the summary cache.


    Parameters
    ----------
    antigravity_cli_home : Path
        Antigravity CLI root (`~/.gemini/antigravity-cli`).
    session_id : str
        Conversation whose files are gone.


    Returns
    -------
    None.


    Raises
    ------
    CorruptSessionError
        When the summary database refuses the change.

    """

    summary_db = antigravity_cli_home / "conversation_summaries.db"
    pb_path = antigravity_cli_home / "jetbox_summaries_proto.pb"
    if summary_db.is_file():
        _check_summary_symlinks(summary_db)
        try:
            with closing(sqlite3.connect(str(summary_db), timeout=5.0)) as conn:
                conn.execute("DELETE FROM conversation_summaries WHERE conversation_id = ?", (session_id,))
                conn.commit()
        except sqlite3.Error as exc:
            raise CorruptSessionError(f"Failed updating summary DB {summary_db}: {exc}") from exc
    if pb_path.is_file():
        fresh = pb_path.with_name(f"{pb_path.name}.{session_id}.tmp")
        fresh.write_bytes(b"".join(_read_other_cache_entries(pb_path, session_id)))
        fresh.replace(pb_path)
