import base64
import re
import sqlite3
from collections.abc import Callable, Mapping
from pathlib import Path

from rehitch.adapters.filesystem import read_bounded_bytes
from rehitch.domain.exceptions import CorruptSessionError

_MEDIA_REF_RE = re.compile(r"media:([0-9a-f]{64})")


def _stored_hash(entry: object) -> str | None:
    uri = entry.get("uri") if isinstance(entry, Mapping) else None
    match = _MEDIA_REF_RE.fullmatch(uri) if isinstance(uri, str) else None
    return match.group(1) if match is not None else None


def _unavailable(entry: Mapping[str, object]) -> str:
    # The words OpenCode itself shows for a file whose bytes are gone.
    mime, name = entry.get("mime"), entry.get("name")
    return f"[media unavailable: {name} ({mime})]" if name else f"[media unavailable: {mime}]"


def _inline_prompt_file(entry: Mapping[str, object], data: str | None) -> dict[str, object]:
    kept = {key: value for key, value in entry.items() if key != "uri"}
    if data is not None:
        return {**kept, "data": data}
    return {**kept, "mime": "text/plain", "data": base64.b64encode(_unavailable(entry).encode("utf-8")).decode("ascii")}


def _inline_tool_file(entry: Mapping[str, object], data: str | None) -> dict[str, object]:
    if data is None:
        return {"type": "text", "text": _unavailable(entry)}
    return {**entry, "uri": f"data:{entry.get('mime')};base64,{data}"}


class _MediaStore:
    def __init__(self, conn: sqlite3.Connection, db_path: Path, max_bytes: int) -> None:
        self._conn = conn
        self._folder = db_path.parent / "blobs"
        self._max_bytes = max_bytes
        self.used_bytes = 0
        self._has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'blob'").fetchone()

    def load(self, digest: str) -> str | None:
        raw: object = None
        path = self._folder / digest
        if path.is_file():
            raw, _ = read_bounded_bytes(path, max_source_bytes=self._max_bytes, reject_symlink=True)
        elif self._has_table:
            row = self._conn.execute("SELECT data FROM blob WHERE hash = ?", (digest,)).fetchone()
            raw = row[0] if row is not None else None
        if not isinstance(raw, bytes):
            return None
        data = base64.b64encode(raw).decode("ascii")
        self.used_bytes += len(data)
        if self.used_bytes > self._max_bytes:
            raise CorruptSessionError("OpenCode session payload exceeds maximum source size limit.")
        return data


def _inline_entries(
    entries: object,
    store: _MediaStore,
    inline: Callable[[Mapping[str, object], str | None], dict[str, object]],
) -> list[object] | None:
    if not isinstance(entries, list) or not any(_stored_hash(entry) for entry in entries):
        return None
    result: list[object] = []
    for entry in entries:
        digest = _stored_hash(entry)
        result.append(inline(entry, store.load(digest)) if digest is not None else entry)
    return result


def inline_stored_media(
    conn: sqlite3.Connection,
    db_path: Path,
    messages: list[dict[str, object]],
    max_bytes: int,
) -> int:

    """

    Put the bytes of stored files back into the messages that name them by hash, as an OpenCode export does.


    Parameters
    ----------
    conn : sqlite3.Connection
        Open read-only connection to `opencode.db`, whose `blob` table holds the files of older releases.
    db_path : Path
        Path of that database, beside which newer releases keep one file per hash in `blobs`.
    messages : list[dict[str, object]]
        Messages of one session, changed in place.
    max_bytes : int
        Maximum permitted size of all files in base64 form.


    Returns
    -------
    used_bytes : int
        Size of the files put back, in base64 form.


    Raises
    ------
    None.

    """

    store = _MediaStore(conn, db_path, max_bytes)
    for message in messages:
        files = _inline_entries(message.get("files"), store, _inline_prompt_file)
        if files is not None:
            message["files"] = files
        content = message.get("content")
        if not isinstance(content, list):
            continue
        parts: list[object] = []
        for part in content:
            state = part.get("state") if isinstance(part, Mapping) else None
            if isinstance(part, Mapping) and isinstance(state, Mapping):
                items = _inline_entries(state.get("content"), store, _inline_tool_file)
                parts.append(part if items is None else {**part, "state": {**state, "content": items}})
            else:
                parts.append(part)
        message["content"] = parts
    return store.used_bytes
