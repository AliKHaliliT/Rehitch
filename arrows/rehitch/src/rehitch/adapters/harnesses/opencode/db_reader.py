import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.sessions import SessionDescriptor


def _ro_sqlite_uri(db_path: Path) -> str:
    encoded = quote(str(db_path.resolve()), safe="/:")
    return f"file:{encoded}?mode=ro"


def _epoch_ms_to_iso(value: object) -> str | None:
    if isinstance(value, (int, float)) and value > 0:
        seconds = float(value) / 1000.0 if value > 10_000_000_000 else float(value)
        return datetime.fromtimestamp(seconds, tz=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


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


def _open_readonly(db_path: Path) -> sqlite3.Connection:
    if db_path.is_symlink():
        raise CorruptSessionError(f"Refusing symlinked OpenCode SQLite DB: {db_path}")
    if not db_path.is_file():
        raise CorruptSessionError(f"Missing OpenCode SQLite DB: {db_path}")
    try:
        return sqlite3.connect(_ro_sqlite_uri(db_path), uri=True, timeout=5)
    except sqlite3.Error as exc:
        raise CorruptSessionError(f"Cannot open OpenCode SQLite DB read-only: {db_path}") from exc


def list_opencode_db_sessions(
    db_path: Path,
    cwd_filter: str | None = None,
) -> list[SessionDescriptor]:

    """

    List OpenCode 2.x and legacy 1.x sessions directly from `opencode.db` using a read-only URI.


    Parameters
    ----------
    db_path : Path
        Path to `opencode.db`.
    cwd_filter : str | None
        Optional workspace directory filter.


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
    byte_size = db_path.stat().st_size
    try:
        with closing(_open_readonly(db_path)) as conn:
            tables = _table_names(conn)
            if "session_v2" in tables:
                descriptors.extend(_list_table_rows(conn, db_path, "session_v2", byte_size, cwd_filter))
            elif "session" in tables:
                descriptors.extend(_list_table_rows(conn, db_path, "session", byte_size, cwd_filter))
    except (CorruptSessionError, sqlite3.Error):
        return []
    descriptors.sort(key=lambda d: d.updated_at or "", reverse=True)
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
        info: dict[str, object] = {}
        raw_data = row_map.get("data")
        if isinstance(raw_data, (str, bytes)):
            try:
                loaded = json.loads(raw_data)
                if isinstance(loaded, Mapping):
                    info = dict(loaded)
            except json.JSONDecodeError:
                pass
        session_id = str(row_map["id"])
        cwd = _extract_location_cwd(info, row_map)
        if cwd_filter and cwd != cwd_filter:
            continue
        title = str(row_map.get("title") or info.get("title") or "").strip() or None
        parent = (
            row_map.get("parent_id")
            or row_map.get("parentID")
            or info.get("parentID")
            or info.get("parent_id")
        )
        parent_id = str(parent) if isinstance(parent, str) and parent.strip() else None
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


def _fetch_v2_bundle(
    conn: sqlite3.Connection,
    session_id: str,
    max_records: int,
) -> tuple[dict[str, object], list[tuple[str, dict[str, object]]]]:
    s_cols = _table_columns(conn, "session_v2")
    s_row = conn.execute(
        f"SELECT {', '.join(s_cols)} FROM session_v2 WHERE id = ?",  # noqa: S608  # validated columns from PRAGMA table_info
        (session_id,),
    ).fetchone()
    if s_row is None:
        raise CorruptSessionError(f"OpenCode v2 session not found in DB: {session_id}")
    row_map = dict(zip(s_cols, s_row, strict=True))
    info = _row_info_dict(row_map, session_id)
    messages = _load_v2_messages(conn, session_id, max_records)
    children = _load_v2_children(conn, s_cols, session_id, max_records)
    return {"schemaVersion": "v2", "info": info, "messages": messages}, children


def _row_info_dict(row_map: Mapping[str, object], session_id: str) -> dict[str, object]:
    info: dict[str, object] = {}
    if isinstance(row_map.get("data"), (str, bytes)):
        loaded = json.loads(str(row_map["data"]))
        if isinstance(loaded, Mapping):
            info = dict(loaded)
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
        if isinstance(mmap.get("data"), (str, bytes)):
            parsed = json.loads(str(mmap["data"]))
            if isinstance(parsed, Mapping):
                msg = dict(parsed)
                msg.setdefault("id", str(mmap.get("id") or f"msg_{len(messages):x}"))
                messages.append(msg)
    return messages


def _load_v2_children(
    conn: sqlite3.Connection,
    s_cols: list[str],
    session_id: str,
    max_records: int,
) -> list[tuple[str, dict[str, object]]]:
    parent_col = "parent_id" if "parent_id" in s_cols else "parentID" if "parentID" in s_cols else None
    if parent_col is None:
        return []
    child_rows = conn.execute(
        f"SELECT {', '.join(s_cols)} FROM session_v2 WHERE {parent_col} = ?",  # noqa: S608  # validated columns
        (session_id,),
    ).fetchall()
    children: list[tuple[str, dict[str, object]]] = []
    for raw in child_rows:
        cmap = dict(zip(s_cols, raw, strict=True))
        cid = str(cmap["id"])
        c_info = _row_info_dict(cmap, cid)
        c_msgs = _load_v2_messages(conn, cid, max_records)
        children.append((cid, {"schemaVersion": "v2", "info": c_info, "messages": c_msgs}))
    return children


def _fetch_legacy_bundle(
    conn: sqlite3.Connection,
    session_id: str,
    max_records: int,
) -> tuple[dict[str, object], list[tuple[str, dict[str, object]]]]:
    s_cols = _table_columns(conn, "session")
    s_row = conn.execute(
        f"SELECT {', '.join(s_cols)} FROM session WHERE id = ?",  # noqa: S608  # validated columns
        (session_id,),
    ).fetchone()
    if s_row is None:
        raise CorruptSessionError(f"Legacy OpenCode session not found in DB: {session_id}")
    row_map = dict(zip(s_cols, s_row, strict=True))
    info = _row_info_dict(row_map, session_id)

    m_cols = _table_columns(conn, "message")
    p_cols = _table_columns(conn, "part")
    m_rows = conn.execute(
        f"SELECT {', '.join(m_cols)} FROM message WHERE session_id = ? ORDER BY rowid ASC",  # noqa: S608  # validated columns
        (session_id,),
    ).fetchall()
    p_rows = conn.execute(
        f"SELECT {', '.join(p_cols)} FROM part WHERE session_id = ? ORDER BY rowid ASC",  # noqa: S608  # validated columns
        (session_id,),
    ).fetchall()
    if len(m_rows) + len(p_rows) > max_records:
        raise CorruptSessionError("Legacy OpenCode DB record count exceeds safety limit.")

    parts_by_msg: dict[str, list[dict[str, object]]] = {}
    for raw in p_rows:
        pmap = dict(zip(p_cols, raw, strict=True))
        mid = str(pmap.get("message_id") or "")
        if isinstance(pmap.get("data"), (str, bytes)):
            parsed_part = json.loads(str(pmap["data"]))
            if isinstance(parsed_part, Mapping):
                parts_by_msg.setdefault(mid, []).append(dict(parsed_part))

    legacy_msgs: list[dict[str, object]] = []
    for raw in m_rows:
        mmap = dict(zip(m_cols, raw, strict=True))
        mid = str(mmap.get("id") or f"msg_{len(legacy_msgs):x}")
        minfo = json.loads(str(mmap.get("data") or "{}"))
        if isinstance(minfo, Mapping):
            dinfo = dict(minfo)
            dinfo.setdefault("id", mid)
            legacy_msgs.append({"info": dinfo, "parts": parts_by_msg.get(mid, [])})
    return {"info": info, "messages": legacy_msgs}, []


def read_opencode_db_bundle(
    db_path: Path,
    session_id: str,
    max_records: int,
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


    Returns
    -------
    loaded : tuple[dict[str, object], list[tuple[str, dict[str, object]]]]
        Parent session payload dictionary and list of `(child_id, child_bundle)` tuples.


    Raises
    ------
    CorruptSessionError
        When the DB schema or target session rows are missing or invalid.

    """

    with closing(_open_readonly(db_path)) as conn:
        tables = _table_names(conn)
        if "session_v2" in tables:
            return _fetch_v2_bundle(conn, session_id, max_records)
        if "session" in tables:
            return _fetch_legacy_bundle(conn, session_id, max_records)
    raise CorruptSessionError(f"Unsupported OpenCode SQLite schema in {db_path}")
