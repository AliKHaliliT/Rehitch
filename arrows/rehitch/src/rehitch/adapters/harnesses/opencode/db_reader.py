import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import MAX_SOURCE_BYTES, paths_match
from rehitch.domain.exceptions import CorruptSessionError, SessionNotFoundError
from rehitch.domain.schemas.sessions import SessionDescriptor


def _ro_sqlite_uri(db_path: Path) -> str:
    return f"{db_path.resolve().as_uri()}?mode=ro"


def _epoch_ms_to_iso(value: object) -> str | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        seconds = float(value) / 1000.0 if value > 10_000_000_000 else float(value)
        return datetime.fromtimestamp(seconds, tz=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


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
        loaded: object = json.loads(text)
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
    if isinstance(loc, Mapping) and isinstance(loc.get("path"), str):
        return str(loc["path"])
    if isinstance(loc, str) and loc.strip():
        return loc.strip()
    for key in ("directory", "cwd"):
        val = row_dict.get(key) or info.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _extract_parent_id(row_map: Mapping[str, object], info: Mapping[str, object]) -> str | None:
    parent = (
        row_map.get("parent_id")
        or row_map.get("parentID")
        or info.get("parentID")
        or info.get("parent_id")
    )
    return str(parent).strip() if isinstance(parent, str) and parent.strip() else None


def _open_readonly(db_path: Path, max_source_bytes: int = MAX_SOURCE_BYTES) -> sqlite3.Connection:
    if db_path.is_symlink():
        raise CorruptSessionError(f"Refusing symlinked OpenCode SQLite DB: {db_path}")
    if not db_path.is_file():
        raise CorruptSessionError(f"Missing OpenCode SQLite DB: {db_path}")
    total_size = db_path.stat().st_size
    for suffix in ("-wal", "-shm"):
        side = db_path.with_name(db_path.name + suffix)
        if side.is_symlink():
            raise CorruptSessionError(f"Refusing symlinked OpenCode SQLite sidecar: {side}")
        if side.is_file() and suffix == "-wal":
            total_size += side.stat().st_size
    if total_size > max_source_bytes:
        raise CorruptSessionError(f"OpenCode SQLite DB exceeds size limit: {db_path}")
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
        Maximum permitted database byte size including WAL sidecar.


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
        with closing(_open_readonly(db_path, max_source_bytes=max_source_bytes)) as conn:
            tables = _table_names(conn)
            for table in ("session_v2", "session"):
                if table not in tables:
                    continue
                for desc in _list_table_rows(conn, db_path, table, byte_size, cwd_filter):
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
) -> list[SessionDescriptor]:
    cols = _table_columns(conn, table)
    if "id" not in cols:
        return []
    rows = conn.execute(f"SELECT {', '.join(cols)} FROM {table}").fetchall()  # noqa: S608  # validated columns from PRAGMA table_info
    descriptors: list[SessionDescriptor] = []
    for raw in rows:
        row_map = dict(zip(cols, raw, strict=True))
        info = _try_decode_json_map(row_map.get("data"))
        session_id = str(row_map["id"])
        cwd = _extract_location_cwd(info, row_map)
        if cwd_filter is not None and not paths_match(cwd, cwd_filter):
            continue
        title = str(row_map.get("title") or info.get("title") or "").strip() or None
        parent_id = _extract_parent_id(row_map, info)
        raw_t = info.get("time")
        t_info: Mapping[str, object] = raw_t if isinstance(raw_t, Mapping) else {}
        started_at = _epoch_ms_to_iso(row_map.get("time_created") or t_info.get("created"))
        updated_at = _epoch_ms_to_iso(row_map.get("time_updated") or t_info.get("updated")) or started_at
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
    if "title" not in info and isinstance(row_map.get("title"), str):
        info["title"] = row_map["title"]
    if "location" not in info and isinstance(row_map.get("directory"), str):
        info["location"] = {"type": "directory", "path": row_map["directory"]}
    if "time" not in info:
        info["time"] = {
            "created": row_map.get("time_created") or 0,
            "updated": row_map.get("time_updated") or row_map.get("time_created") or 0,
        }
    return info


def _load_v2_messages(
    conn: sqlite3.Connection,
    session_id: str,
    max_records: int,
) -> list[dict[str, object]]:
    m_cols = _table_columns(conn, "session_message")
    order_col = "time_created ASC, rowid ASC" if "time_created" in m_cols else "rowid ASC"
    m_rows = conn.execute(
        f"SELECT {', '.join(m_cols)} FROM session_message WHERE session_id = ? ORDER BY {order_col}",  # noqa: S608  # validated columns
        (session_id,),
    ).fetchall()
    if len(m_rows) > max_records:
        raise CorruptSessionError("OpenCode DB message count exceeds safety limit.")
    messages: list[dict[str, object]] = []
    for raw in m_rows:
        mmap = dict(zip(m_cols, raw, strict=True))
        parsed = _decode_json_field(mmap.get("data"))
        if isinstance(parsed, Mapping):
            msg = dict(parsed)
            msg.setdefault("id", str(mmap.get("id") or f"msg_{len(messages):x}"))
            messages.append(msg)
    return messages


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
        all_rows = conn.execute(f"SELECT {', '.join(s_cols)} FROM {table}").fetchall()  # noqa: S608  # validated columns
        for raw in all_rows:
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
    session_id: str,
    max_records: int,
) -> tuple[dict[str, object], list[tuple[str, dict[str, object]]]] | None:
    s_cols = _table_columns(conn, "session_v2")
    s_row = conn.execute(
        f"SELECT {', '.join(s_cols)} FROM session_v2 WHERE id = ?",  # noqa: S608  # validated columns from PRAGMA table_info
        (session_id,),
    ).fetchone()
    if s_row is None:
        return None
    row_map = dict(zip(s_cols, s_row, strict=True))
    info = _row_info_dict(row_map, session_id)
    messages = _load_v2_messages(conn, session_id, max_records)
    children: list[tuple[str, dict[str, object]]] = []
    for cmap in _find_child_rows(conn, "session_v2", s_cols, session_id):
        cid = str(cmap["id"])
        c_info = _row_info_dict(cmap, cid)
        c_msgs = _load_v2_messages(conn, cid, max_records)
        children.append((cid, {"schemaVersion": "v2", "info": c_info, "messages": c_msgs}))
    return {"schemaVersion": "v2", "info": info, "messages": messages}, children


def _load_legacy_parts(
    conn: sqlite3.Connection,
    session_id: str,
    msg_ids: list[str],
    p_cols: list[str],
) -> list[tuple[object, ...]]:
    order_col = "time_created ASC, rowid ASC" if "time_created" in p_cols else "rowid ASC"
    if "session_id" in p_cols:
        return conn.execute(
            f"SELECT {', '.join(p_cols)} FROM part WHERE session_id = ? ORDER BY {order_col}",  # noqa: S608  # validated columns
            (session_id,),
        ).fetchall()
    if not msg_ids or "message_id" not in p_cols:
        return []
    placeholders = ", ".join("?" for _ in msg_ids)
    return conn.execute(
        f"SELECT {', '.join(p_cols)} FROM part WHERE message_id IN ({placeholders}) ORDER BY {order_col}",  # noqa: S608  # validated columns
        msg_ids,
    ).fetchall()


def _load_legacy_session_messages(
    conn: sqlite3.Connection,
    session_id: str,
    max_records: int,
) -> list[dict[str, object]]:
    m_cols = _table_columns(conn, "message")
    p_cols = _table_columns(conn, "part")
    m_order = "time_created ASC, rowid ASC" if "time_created" in m_cols else "rowid ASC"
    m_rows = conn.execute(
        f"SELECT {', '.join(m_cols)} FROM message WHERE session_id = ? ORDER BY {m_order}",  # noqa: S608  # validated columns
        (session_id,),
    ).fetchall()
    msg_ids = [str(dict(zip(m_cols, raw, strict=True)).get("id") or "") for raw in m_rows]
    p_rows = _load_legacy_parts(conn, session_id, [mid for mid in msg_ids if mid], p_cols)
    if len(m_rows) + len(p_rows) > max_records:
        raise CorruptSessionError("Legacy OpenCode DB record count exceeds safety limit.")

    parts_by_msg: dict[str, list[dict[str, object]]] = {}
    for raw in p_rows:
        pmap = dict(zip(p_cols, raw, strict=True))
        mid = str(pmap.get("message_id") or "")
        parsed_part = _decode_json_field(pmap.get("data"))
        if isinstance(parsed_part, Mapping):
            parts_by_msg.setdefault(mid, []).append(dict(parsed_part))

    legacy_msgs: list[dict[str, object]] = []
    for raw in m_rows:
        mmap = dict(zip(m_cols, raw, strict=True))
        mid = str(mmap.get("id") or f"msg_{len(legacy_msgs):x}")
        minfo = _decode_json_field(mmap.get("data"))
        if isinstance(minfo, Mapping):
            dinfo = dict(minfo)
            dinfo.setdefault("id", mid)
            legacy_msgs.append({"info": dinfo, "parts": parts_by_msg.get(mid, [])})
    return legacy_msgs


def _fetch_legacy_bundle(
    conn: sqlite3.Connection,
    session_id: str,
    max_records: int,
    include_children: bool = True,
) -> tuple[dict[str, object], list[tuple[str, dict[str, object]]]] | None:
    s_cols = _table_columns(conn, "session")
    s_row = conn.execute(
        f"SELECT {', '.join(s_cols)} FROM session WHERE id = ?",  # noqa: S608  # validated columns
        (session_id,),
    ).fetchone()
    if s_row is None:
        return None
    row_map = dict(zip(s_cols, s_row, strict=True))
    info = _row_info_dict(row_map, session_id)
    legacy_msgs = _load_legacy_session_messages(conn, session_id, max_records)
    children: list[tuple[str, dict[str, object]]] = []
    if include_children:
        for cmap in _find_child_rows(conn, "session", s_cols, session_id):
            cid = str(cmap["id"])
            child_res = _fetch_legacy_bundle(conn, cid, max_records, include_children=False)
            if child_res is not None:
                children.append((cid, child_res[0]))
    return {"info": info, "messages": legacy_msgs}, children


def read_opencode_db_bundle(
    db_path: Path,
    session_id: str,
    max_records: int,
    max_source_bytes: int = MAX_SOURCE_BYTES,
) -> tuple[dict[str, object], list[tuple[str, dict[str, object]]]]:

    """

    Read one OpenCode session and its direct child sessions safely from a read-only SQLite DB.


    Parameters
    ----------
    db_path : Path
        Path to `opencode.db`.
    session_id : str
        Target session identifier (`ses_...`).
    max_records : int
        Maximum permitted message/part rows before rejecting as oversized.
    max_source_bytes : int
        Maximum permitted database byte size including WAL sidecar.


    Returns
    -------
    loaded : tuple[dict[str, object], list[tuple[str, dict[str, object]]]]
        Parent session payload dictionary and list of `(child_id, child_bundle)` tuples.


    Raises
    ------
    CorruptSessionError
        When the DB schema or row payloads are malformed or exceed limits.
    SessionNotFoundError
        When `session_id` does not exist in `session_v2` or legacy `session` tables.

    """

    try:
        with closing(_open_readonly(db_path, max_source_bytes=max_source_bytes)) as conn:
            tables = _table_names(conn)
            if "session_v2" not in tables and "session" not in tables:
                raise CorruptSessionError(f"Unsupported OpenCode SQLite schema in {db_path}")
            if "session_v2" in tables:
                v2_res = _fetch_v2_bundle(conn, session_id, max_records)
                if v2_res is not None:
                    return v2_res
            if "session" in tables:
                legacy_res = _fetch_legacy_bundle(conn, session_id, max_records)
                if legacy_res is not None:
                    return legacy_res
    except sqlite3.Error as exc:
        raise CorruptSessionError(f"Failed reading OpenCode SQLite DB {db_path}: {exc}") from exc
    raise SessionNotFoundError(f"OpenCode session not found in DB {db_path}: {session_id}")
