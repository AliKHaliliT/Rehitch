import json
import os
import re
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import MAX_SOURCE_BYTES, paths_match
from rehitch.adapters.harnesses.opencode.media import inline_stored_media
from rehitch.adapters.harnesses.opencode.timestamps import epoch_ms_to_iso
from rehitch.core.json_text import load_json
from rehitch.domain.exceptions import CorruptSessionError, SessionNotFoundError
from rehitch.domain.schemas.sessions import SessionDescriptor


_WINDOWS_STORED_PATH_RE = re.compile(r"[A-Za-z]:/|//")
_SESSION_TIMES = ("created", "updated", "busy", "idle", "viewed", "archived")


def _host_path(stored: str) -> str:
    # OpenCode stores a Windows path with forward slashes and turns them back when it reads the row.
    return stored.replace("/", "\\") if os.name == "nt" and _WINDOWS_STORED_PATH_RE.match(stored) else stored


def _ro_sqlite_uri(db_path: Path) -> str:
    return f"{db_path.resolve().as_uri()}?mode=ro"


def _decode_json_field(raw: object) -> object | None:
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    elif isinstance(raw, str):
        text = raw
    else:
        return None
    if not text.strip():
        return None
    try:
        loaded: object = load_json(text)
    except json.JSONDecodeError as exc:
        raise CorruptSessionError(f"Malformed JSON in OpenCode SQLite row: {exc}") from exc
    return loaded


def _try_decode_json_map(raw: object) -> dict[str, object]:
    try:
        loaded = _decode_json_field(raw)
    except CorruptSessionError:
        return {}
    return dict(loaded) if isinstance(loaded, Mapping) else {}


def _table_names(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {str(row[0]) for row in rows}


def _table_columns(conn: sqlite3.Connection, table: str) -> list[str]:
    rows = conn.execute(f"PRAGMA table_info('{table}')").fetchall()  # noqa: S608  # fixed internal table names only
    return [str(row[1]) for row in rows]


def _extract_location_cwd(info: Mapping[str, object], row_dict: Mapping[str, object]) -> str | None:
    loc = info.get("location")
    if isinstance(loc, Mapping):
        loc = loc.get("directory") or loc.get("path")
    if isinstance(loc, str) and loc.strip():
        return loc.strip()
    for key in ("directory", "cwd"):
        val = row_dict.get(key) or info.get(key)
        if isinstance(val, str) and val.strip():
            return _host_path(val.strip())
    return None


def _extract_parent_id(row_map: Mapping[str, object], info: Mapping[str, object]) -> str | None:
    parent = (
        row_map.get("parent_id")
        or row_map.get("parentID")
        or info.get("parentID")
        or info.get("parent_id")
    )
    return str(parent).strip() if isinstance(parent, str) and parent.strip() else None


def _raw_field_bytes(raw: object) -> int:
    if isinstance(raw, bytes):
        return len(raw)
    if isinstance(raw, str):
        return len(raw.encode("utf-8"))
    return 0


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    if db_path.is_symlink():
        raise CorruptSessionError(f"Refusing symlinked OpenCode SQLite DB: {db_path}")
    if not db_path.is_file():
        raise CorruptSessionError(f"Missing OpenCode SQLite DB: {db_path}")
    for suffix in ("-wal", "-shm"):
        side = db_path.with_name(db_path.name + suffix)
        if side.is_symlink():
            raise CorruptSessionError(f"Refusing symlinked OpenCode SQLite sidecar: {side}")
    try:
        return sqlite3.connect(_ro_sqlite_uri(db_path), uri=True, timeout=5)
    except sqlite3.Error as exc:
        raise CorruptSessionError(f"Cannot open OpenCode SQLite DB read-only: {db_path}") from exc


def _timestamp_epoch(raw: str | None) -> float:
    if not raw:
        return -1.0
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.timestamp()
    except ValueError:
        return -1.0


def list_opencode_db_sessions(
    db_path: Path,
    cwd_filter: str | None = None,
    max_source_bytes: int = MAX_SOURCE_BYTES,
) -> list[SessionDescriptor]:

    """

    List OpenCode 2.x and legacy 1.x sessions directly from `opencode.db` using a read-only URI.


    Parameters
    ----------
    db_path : Path
        Path to `opencode.db`.
    cwd_filter : str | None
        Optional workspace directory filter.
    max_source_bytes : int
        Maximum permitted byte size for any single session metadata payload row.


    Returns
    -------
    descriptors : list[SessionDescriptor]
        Discovered OpenCode session metadata rows without reading message bodies.


    Raises
    ------
    None.

    """

    if not db_path.is_file() or db_path.is_symlink():
        return []
    descriptors: list[SessionDescriptor] = []
    seen_ids: set[str] = set()
    byte_size = db_path.stat().st_size
    try:
        with closing(_open_readonly(db_path)) as conn:
            tables = _table_names(conn)
            for table in ("session_v2", "session"):
                if table not in tables:
                    continue
                for desc in _list_table_rows(
                    conn, db_path, table, byte_size, cwd_filter, max_source_bytes
                ):
                    if desc.session_id not in seen_ids:
                        descriptors.append(desc)
                        seen_ids.add(desc.session_id)
    except (CorruptSessionError, sqlite3.Error):
        return []
    descriptors.sort(key=lambda d: _timestamp_epoch(d.updated_at), reverse=True)
    return descriptors


def _list_table_rows(
    conn: sqlite3.Connection,
    db_path: Path,
    table: str,
    byte_size: int,
    cwd_filter: str | None,
    max_source_bytes: int,
) -> list[SessionDescriptor]:
    cols = _table_columns(conn, table)
    if "id" not in cols:
        return []
    cursor = conn.execute(f"SELECT {', '.join(cols)} FROM {table}")  # noqa: S608  # validated columns from PRAGMA table_info
    descriptors: list[SessionDescriptor] = []
    for raw in cursor:
        row_map = dict(zip(cols, raw, strict=True))
        if _raw_field_bytes(row_map.get("data")) > max_source_bytes:
            continue
        info = _try_decode_json_map(row_map.get("data"))
        session_id = str(row_map["id"])
        cwd = _extract_location_cwd(info, row_map)
        if cwd_filter is not None and not paths_match(cwd, cwd_filter):
            continue
        title = str(row_map.get("title") or info.get("title") or "").strip() or None
        parent_id = _extract_parent_id(row_map, info)
        raw_t = info.get("time")
        t_info: Mapping[str, object] = raw_t if isinstance(raw_t, Mapping) else {}
        started_at = epoch_ms_to_iso(row_map.get("time_created") or t_info.get("created"))
        updated_at = epoch_ms_to_iso(row_map.get("time_updated") or t_info.get("updated")) or started_at
        descriptors.append(
            SessionDescriptor(
                session_id=session_id,
                harness="opencode",
                source_path=f"{db_path}#{session_id}",
                cwd=cwd,
                title=title,
                started_at=started_at,
                updated_at=updated_at,
                byte_size=byte_size,
                is_subagent=bool(parent_id),
                parent_session_id=parent_id,
            )
        )
    return descriptors


def _row_info_dict(row_map: Mapping[str, object], session_id: str) -> dict[str, object]:
    loaded = _decode_json_field(row_map.get("data"))
    info: dict[str, object] = dict(loaded) if isinstance(loaded, Mapping) else {}
    info.setdefault("id", session_id)
    parent_id = _extract_parent_id(row_map, info)
    if parent_id is not None:
        info["parentID"] = parent_id
    columns = {
        "projectID": row_map.get("project_id"),
        "title": row_map.get("title"),
        "agent": row_map.get("agent"),
        "model": _try_decode_json_map(row_map.get("model")) or None,
        "outcome": row_map.get("idle_outcome"),
        "subpath": row_map.get("path") or None,
        "metadata": _try_decode_json_map(row_map.get("metadata")) or None,
        "cost": row_map.get("cost") or 0,
        "tokens": {
            "input": row_map.get("tokens_input") or 0,
            "output": row_map.get("tokens_output") or 0,
            "reasoning": row_map.get("tokens_reasoning") or 0,
            "cache": {"read": row_map.get("tokens_cache_read") or 0, "write": row_map.get("tokens_cache_write") or 0},
        },
    }
    for key, value in columns.items():
        if value is not None:
            info.setdefault(key, value)
    directory = row_map.get("directory")
    if "location" not in info and isinstance(directory, str):
        info["location"] = {"directory": _host_path(directory)}
    if "time" not in info:
        times = {name: row_map.get(f"time_{name}") for name in _SESSION_TIMES}
        times["created"] = times["created"] or 0
        times["updated"] = times["updated"] or times["created"]
        info["time"] = {name: value for name, value in times.items() if value is not None}
    return info


def _load_v2_parts(
    conn: sqlite3.Connection,
    session_id: str,
    max_records: int,
    max_source_bytes: int,
) -> tuple[dict[str, list[object]], int]:
    parts: dict[str, list[object]] = {}
    consumed_bytes = 0
    cursor = conn.execute(
        "SELECT message_id, type, data FROM session_part WHERE session_id = ? ORDER BY message_id, ordinal",
        (session_id,),
    )
    for count, (message_id, part_type, raw_data) in enumerate(cursor, start=1):
        if count > max_records:
            raise CorruptSessionError("OpenCode DB message part count exceeds safety limit.")
        consumed_bytes += _raw_field_bytes(raw_data)
        if consumed_bytes > max_source_bytes:
            raise CorruptSessionError("OpenCode session payload exceeds maximum source size limit.")
        parsed = _decode_json_field(raw_data)
        if isinstance(parsed, Mapping):
            parts.setdefault(str(message_id), []).append({**parsed, "type": str(part_type)})
    return parts, consumed_bytes


def _load_v2_messages(
    conn: sqlite3.Connection,
    session_id: str,
    max_records: int,
    max_source_bytes: int,
) -> tuple[list[dict[str, object]], int]:
    m_cols = _table_columns(conn, "session_message")
    order_col = "seq ASC" if "seq" in m_cols else "time_created ASC, rowid ASC" if "time_created" in m_cols else "rowid ASC"
    parts: dict[str, list[object]] = {}
    consumed_bytes = 0
    if "session_part" in _table_names(conn):
        parts, consumed_bytes = _load_v2_parts(conn, session_id, max_records, max_source_bytes)
    cursor = conn.execute(
        f"SELECT {', '.join(m_cols)} FROM session_message WHERE session_id = ? ORDER BY {order_col}",  # noqa: S608  # validated columns
        (session_id,),
    )
    messages: list[dict[str, object]] = []
    row_count = 0
    for raw in cursor:
        row_count += 1
        if row_count > max_records:
            raise CorruptSessionError("OpenCode DB message count exceeds safety limit.")
        mmap = dict(zip(m_cols, raw, strict=True))
        raw_data = mmap.get("data")
        consumed_bytes += _raw_field_bytes(raw_data)
        if consumed_bytes > max_source_bytes:
            raise CorruptSessionError("OpenCode session payload exceeds maximum source size limit.")
        parsed = _decode_json_field(raw_data)
        if isinstance(parsed, Mapping):
            msg = dict(parsed)
            msg.setdefault("id", str(mmap.get("id") or f"msg_{len(messages):x}"))
            if isinstance(mmap.get("type"), str):
                msg["type"] = mmap["type"]
            stored_parts = parts.get(str(msg["id"]))
            if stored_parts:
                # OpenCode reads content that an older release left in the message after the parts.
                inline = msg.get("content")
                msg["content"] = [*stored_parts, *(inline if isinstance(inline, list) else [])]
            messages.append(msg)
    return messages, consumed_bytes


def _find_child_rows(
    conn: sqlite3.Connection,
    table: str,
    s_cols: list[str],
    session_id: str,
) -> list[dict[str, object]]:
    parent_col = "parent_id" if "parent_id" in s_cols else "parentID" if "parentID" in s_cols else None
    matched: list[dict[str, object]] = []
    seen: set[str] = set()
    if parent_col is not None:
        direct = conn.execute(
            f"SELECT {', '.join(s_cols)} FROM {table} WHERE {parent_col} = ?",  # noqa: S608  # validated columns
            (session_id,),
        ).fetchall()
        for raw in direct:
            cmap = dict(zip(s_cols, raw, strict=True))
            cid = str(cmap["id"])
            matched.append(cmap)
            seen.add(cid)
    if "data" in s_cols:
        cursor = conn.execute(f"SELECT {', '.join(s_cols)} FROM {table}")  # noqa: S608  # validated columns
        for raw in cursor:
            cmap = dict(zip(s_cols, raw, strict=True))
            cid = str(cmap["id"])
            if cid in seen or cid == session_id:
                continue
            info = _try_decode_json_map(cmap.get("data"))
            if _extract_parent_id(cmap, info) == session_id:
                matched.append(cmap)
                seen.add(cid)
    return matched


def _fetch_v2_bundle(
    conn: sqlite3.Connection,
    db_path: Path,
    session_id: str,
    max_records: int,
    max_source_bytes: int,
) -> tuple[dict[str, object], list[tuple[str, dict[str, object]]]] | None:
    s_cols = _table_columns(conn, "session_v2")
    s_row = conn.execute(
        f"SELECT {', '.join(s_cols)} FROM session_v2 WHERE id = ?",  # noqa: S608  # validated columns from PRAGMA table_info
        (session_id,),
    ).fetchone()
    if s_row is None:
        return None
    row_map = dict(zip(s_cols, s_row, strict=True))
    used_bytes = _raw_field_bytes(row_map.get("data"))
    if used_bytes > max_source_bytes:
        raise CorruptSessionError("OpenCode session payload exceeds maximum source size limit.")
    info = _row_info_dict(row_map, session_id)
    messages, msg_bytes = _load_v2_messages(conn, session_id, max_records, max_source_bytes - used_bytes)
    used_bytes += msg_bytes
    used_bytes += inline_stored_media(conn, db_path, messages, max_source_bytes - used_bytes)
    descendants: list[tuple[str, dict[str, object]]] = []
    seen = {session_id}
    waiting = _find_child_rows(conn, "session_v2", s_cols, session_id)
    while waiting:
        cmap = waiting.pop(0)
        cid = str(cmap["id"])
        if cid in seen:
            continue
        seen.add(cid)
        used_bytes += _raw_field_bytes(cmap.get("data"))
        if used_bytes > max_source_bytes:
            raise CorruptSessionError("OpenCode session payload exceeds maximum source size limit.")
        c_msgs, c_bytes = _load_v2_messages(conn, cid, max_records, max_source_bytes - used_bytes)
        used_bytes += c_bytes
        used_bytes += inline_stored_media(conn, db_path, c_msgs, max_source_bytes - used_bytes)
        descendants.append((cid, {"info": _row_info_dict(cmap, cid), "messages": c_msgs}))
        waiting.extend(_find_child_rows(conn, "session_v2", s_cols, cid))
    return {"info": info, "messages": messages}, descendants


def _iter_legacy_parts(
    conn: sqlite3.Connection,
    session_id: str,
    msg_ids: list[str],
    p_cols: list[str],
) -> sqlite3.Cursor | list[tuple[object, ...]]:
    order_col = "time_created ASC, rowid ASC" if "time_created" in p_cols else "rowid ASC"
    if "session_id" in p_cols:
        return conn.execute(
            f"SELECT {', '.join(p_cols)} FROM part WHERE session_id = ? ORDER BY {order_col}",  # noqa: S608  # validated columns
            (session_id,),
        )
    if not msg_ids or "message_id" not in p_cols:
        return []
    placeholders = ", ".join("?" for _ in msg_ids)
    return conn.execute(
        f"SELECT {', '.join(p_cols)} FROM part WHERE message_id IN ({placeholders}) ORDER BY {order_col}",  # noqa: S608  # validated columns
        msg_ids,
    )


def _load_legacy_parts_map(
    conn: sqlite3.Connection,
    session_id: str,
    msg_ids: list[str],
    p_cols: list[str],
    row_count: int,
    max_records: int,
    consumed_bytes: int,
    max_source_bytes: int,
) -> tuple[dict[str, list[dict[str, object]]], int]:
    parts_by_msg: dict[str, list[dict[str, object]]] = {}
    for raw in _iter_legacy_parts(conn, session_id, msg_ids, p_cols):
        row_count += 1
        if row_count > max_records:
            raise CorruptSessionError("Legacy OpenCode DB record count exceeds safety limit.")
        pmap = dict(zip(p_cols, raw, strict=True))
        raw_data = pmap.get("data")
        consumed_bytes += _raw_field_bytes(raw_data)
        if consumed_bytes > max_source_bytes:
            raise CorruptSessionError("OpenCode session payload exceeds maximum source size limit.")
        mid = str(pmap.get("message_id") or "")
        parsed_part = _decode_json_field(raw_data)
        if isinstance(parsed_part, Mapping):
            parts_by_msg.setdefault(mid, []).append(dict(parsed_part))
    return parts_by_msg, consumed_bytes


def _load_legacy_session_messages(
    conn: sqlite3.Connection,
    session_id: str,
    max_records: int,
    max_source_bytes: int,
) -> tuple[list[dict[str, object]], int]:
    m_cols = _table_columns(conn, "message")
    p_cols = _table_columns(conn, "part")
    m_order = "time_created ASC, rowid ASC" if "time_created" in m_cols else "rowid ASC"
    m_cursor = conn.execute(
        f"SELECT {', '.join(m_cols)} FROM message WHERE session_id = ? ORDER BY {m_order}",  # noqa: S608  # validated columns
        (session_id,),
    )
    msg_entries: list[tuple[str, dict[str, object]]] = []
    msg_ids: list[str] = []
    row_count = 0
    consumed_bytes = 0
    for raw in m_cursor:
        row_count += 1
        if row_count > max_records:
            raise CorruptSessionError("Legacy OpenCode DB record count exceeds safety limit.")
        mmap = dict(zip(m_cols, raw, strict=True))
        raw_data = mmap.get("data")
        consumed_bytes += _raw_field_bytes(raw_data)
        if consumed_bytes > max_source_bytes:
            raise CorruptSessionError("OpenCode session payload exceeds maximum source size limit.")
        mid = str(mmap.get("id") or f"msg_{len(msg_entries):x}")
        if mmap.get("id"):
            msg_ids.append(mid)
        minfo = _decode_json_field(raw_data)
        if isinstance(minfo, Mapping):
            dinfo = dict(minfo)
            dinfo.setdefault("id", mid)
            msg_entries.append((mid, dinfo))

    parts_by_msg, consumed_bytes = _load_legacy_parts_map(
        conn, session_id, msg_ids, p_cols, row_count, max_records, consumed_bytes, max_source_bytes
    )
    legacy_msgs: list[dict[str, object]] = [
        {"info": dinfo, "parts": parts_by_msg.get(mid, [])} for mid, dinfo in msg_entries
    ]
    return legacy_msgs, consumed_bytes


def _fetch_legacy_bundle(
    conn: sqlite3.Connection,
    session_id: str,
    max_records: int,
    max_source_bytes: int,
    include_children: bool = True,
) -> tuple[dict[str, object], list[tuple[str, dict[str, object]]], int] | None:
    s_cols = _table_columns(conn, "session")
    s_row = conn.execute(
        f"SELECT {', '.join(s_cols)} FROM session WHERE id = ?",  # noqa: S608  # validated columns
        (session_id,),
    ).fetchone()
    if s_row is None:
        return None
    row_map = dict(zip(s_cols, s_row, strict=True))
    used_bytes = _raw_field_bytes(row_map.get("data"))
    if used_bytes > max_source_bytes:
        raise CorruptSessionError("OpenCode session payload exceeds maximum source size limit.")
    info = _row_info_dict(row_map, session_id)
    legacy_msgs, msg_bytes = _load_legacy_session_messages(
        conn, session_id, max_records, max_source_bytes - used_bytes
    )
    used_bytes += msg_bytes
    children: list[tuple[str, dict[str, object]]] = []
    if include_children:
        for cmap in _find_child_rows(conn, "session", s_cols, session_id):
            cid = str(cmap["id"])
            child_res = _fetch_legacy_bundle(
                conn, cid, max_records, max_source_bytes - used_bytes, include_children=False
            )
            if child_res is not None:
                children.append((cid, child_res[0]))
                used_bytes += child_res[2]
    return {"info": info, "messages": legacy_msgs}, children, used_bytes


def read_opencode_db_bundle(
    db_path: Path,
    session_id: str,
    max_records: int,
    max_source_bytes: int = MAX_SOURCE_BYTES,
) -> tuple[dict[str, object], list[tuple[str, dict[str, object]]]]:

    """

    Read one OpenCode session and the sessions its subagents ran in safely from a read-only SQLite DB.


    Parameters
    ----------
    db_path : Path
        Path to `opencode.db`.
    session_id : str
        Target session identifier (`ses_...`).
    max_records : int
        Maximum permitted message/part rows before rejecting as oversized.
    max_source_bytes : int
        Maximum permitted cumulative UTF-8 payload bytes for the fetched session and its descendants.


    Returns
    -------
    loaded : tuple[dict[str, object], list[tuple[str, dict[str, object]]]]
        Session payload dictionary and `(session_id, bundle)` tuples of its descendants, each after its own
        parent. A session of OpenCode 1.x comes with its direct children only.


    Raises
    ------
    CorruptSessionError
        When the DB schema or row payloads are malformed or exceed limits.
    SessionNotFoundError
        When `session_id` does not exist in `session_v2` or legacy `session` tables.

    """

    try:
        with closing(_open_readonly(db_path)) as conn:
            tables = _table_names(conn)
            if "session_v2" not in tables and "session" not in tables:
                raise CorruptSessionError(f"Unsupported OpenCode SQLite schema in {db_path}")
            if "session_v2" in tables:
                v2_res = _fetch_v2_bundle(conn, db_path, session_id, max_records, max_source_bytes)
                if v2_res is not None:
                    return v2_res
            if "session" in tables:
                legacy_res = _fetch_legacy_bundle(conn, session_id, max_records, max_source_bytes)
                if legacy_res is not None:
                    return legacy_res[0], legacy_res[1]
    except sqlite3.Error as exc:
        raise CorruptSessionError(f"Failed reading OpenCode SQLite DB {db_path}: {exc}") from exc
    raise SessionNotFoundError(f"OpenCode session not found in DB {db_path}: {session_id}")


def holds_opencode_session(db_path: Path, session_id: str) -> bool:

    """

    Tell whether a session is in the database.


    Parameters
    ----------
    db_path : Path
        OpenCode's database, opened read-only.
    session_id : str
        Session ID (`ses_...`) to look for.


    Returns
    -------
    held : bool
        `False` when the session or the whole database is gone.


    Raises
    ------
    CorruptSessionError
        When the database cannot be read.

    """

    if not db_path.is_file():
        return False
    try:
        with closing(_open_readonly(db_path)) as conn:
            present = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            return any(
                conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (session_id,)).fetchone() is not None  # noqa: S608  # fixed table names
                for table in ("session_v2", "session")
                if table in present
            )
    except sqlite3.Error as exc:
        raise CorruptSessionError(f"Cannot read the OpenCode database {db_path}: {exc}") from exc
