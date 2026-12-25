import json
import re
import shutil
import sqlite3
import uuid
from collections.abc import Iterable, Mapping
from contextlib import closing
from pathlib import Path
from typing import NamedTuple

from rehitch.adapters.harnesses.antigravity.native_to_domain import (
    _copy_sqlite_snapshot,
    _open_sqlite_snapshot,
)
from rehitch.core.json_text import load_json
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.bundles import NativePayloadFile

CHILD_DATABASE = "child_primary"
CHILD_SUMMARY = "child_summary_meta"
CHILD_BRAIN_FILE = "child_brain_file"
CHILD_KINDS = frozenset({CHILD_DATABASE, CHILD_SUMMARY, CHILD_BRAIN_FILE})

_CHILD_ARCNAME_RE = re.compile(r"native/antigravity/children/([0-9]{1,5})/.+", re.DOTALL)
# Agy writes its IDs this way. The fixed length lets one take the place of another inside a protobuf message.
_ID_RE = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


class ChildSummary(NamedTuple):

    """

    What the summary database of Antigravity records about one child conversation.

    """

    conversation_id: str
    parent_conversation_id: str
    title: str
    preview: str
    last_modified_time: str
    agent_name: str
    status: str
    killed: bool


class BundledChild(NamedTuple):

    """

    One child conversation of a bundle, with its distance from the session the bundle is of.

    """

    summary: ChildSummary
    created_time: str
    git_branch: str
    nesting_depth: int
    database: bytes
    brain_files: tuple[NativePayloadFile, ...]


def is_replaceable_id(value: str) -> bool:

    """

    Tell whether `value` has the form in which Antigravity writes a conversation ID.


    Parameters
    ----------
    value : str
        Conversation ID from a store or a bundle.


    Returns
    -------
    matches : bool
        `True` for a lowercase UUID with its hyphens.


    Raises
    ------
    None.

    """

    return _ID_RE.fullmatch(value) is not None


def find_descendants(antigravity_cli_home: Path, session_id: str) -> list[ChildSummary]:

    """

    List the conversations that `session_id` started, those they started in turn, and so on.


    Parameters
    ----------
    antigravity_cli_home : Path
        Antigravity CLI root holding `conversation_summaries.db`.
    session_id : str
        Conversation whose family is wanted.


    Returns
    -------
    descendants : list[ChildSummary]
        Each descendant once, a parent always before its children. Empty when the database cannot be read.


    Raises
    ------
    None.

    """

    summary_db = antigravity_cli_home / "conversation_summaries.db"
    if not summary_db.is_file() or summary_db.is_symlink():
        return []
    try:
        tmp_dir, snapshot, _ = _copy_sqlite_snapshot(summary_db, 67_108_864)
    except CorruptSessionError:
        return []
    try:
        with closing(_open_sqlite_snapshot(snapshot)) as conn:
            rows = conn.execute(
                "SELECT conversation_id, parent_conversation_id, title, preview, last_modified_time, agent_name, "
                "status, killed FROM conversation_summaries WHERE parent_conversation_id != '' "
                "ORDER BY last_modified_time ASC"
            ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    by_parent: dict[str, list[ChildSummary]] = {}
    for row in rows:
        child_id, parent_id, title, preview, modified, agent, status = (
            str(value) if value is not None else "" for value in row[:7]
        )
        summary = ChildSummary(child_id, parent_id, title, preview, modified, agent, status, killed=bool(row[7]))
        by_parent.setdefault(parent_id, []).append(summary)
    found: list[ChildSummary] = []
    seen = {session_id}
    waiting = [session_id]
    for parent_id in waiting:
        for child in by_parent.get(parent_id, ()):
            if child.conversation_id not in seen:
                seen.add(child.conversation_id)
                waiting.append(child.conversation_id)
                found.append(child)
    return found


def pack_child(
    number: int,
    summary: ChildSummary,
    created_time: str | None,
    git_branch: str | None,
    database: bytes,
    brain_files: Iterable[NativePayloadFile],
) -> list[NativePayloadFile]:

    """

    Lay out one child conversation under `native/antigravity/children/<number>/`.


    Parameters
    ----------
    number : int
        Folder of the child inside the bundle.
    summary : ChildSummary
        Record of the child in the summary database.
    created_time : str | None
        Creation time from the child's own database.
    git_branch : str | None
        Branch from the child's own database.
    database : bytes
        Consistent snapshot of the child's conversation database.
    brain_files : Iterable[NativePayloadFile]
        Files of the child's brain folder as collected for a session.


    Returns
    -------
    files : list[NativePayloadFile]
        Database, summary, and brain files under the sidecar kinds of a child.


    Raises
    ------
    None.

    """

    folder = f"native/antigravity/children/{number}"
    meta = {**summary._asdict(), "created_time": created_time or "", "git_branch": git_branch or ""}
    return [
        NativePayloadFile(
            arcname=f"{folder}/session.db",
            role="native_sidecar",
            sidecar_kind=CHILD_DATABASE,
            relpath=f"{summary.conversation_id}.db",
            data=database,
        ),
        NativePayloadFile(
            arcname=f"{folder}/summary.json",
            role="native_sidecar",
            sidecar_kind=CHILD_SUMMARY,
            relpath="summary.json",
            data=json.dumps(meta, ensure_ascii=False, indent=2).encode("utf-8", "backslashreplace"),
        ),
        *(
            item.model_copy(update={"arcname": f"{folder}/brain/{item.relpath}", "sidecar_kind": CHILD_BRAIN_FILE})
            for item in brain_files
        ),
    ]


def _read_child(files: list[NativePayloadFile]) -> BundledChild:
    databases = [item.data for item in files if item.sidecar_kind == CHILD_DATABASE]
    summaries = [item.data for item in files if item.sidecar_kind == CHILD_SUMMARY]
    if len(databases) != 1 or len(summaries) != 1:
        raise CorruptSessionError("A child conversation in this Antigravity bundle has no database or no summary.")
    try:
        meta = load_json(summaries[0].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CorruptSessionError(f"Malformed summary of a child conversation in this bundle: {exc}") from exc
    if not isinstance(meta, Mapping):
        raise CorruptSessionError("The summary of a child conversation in this bundle is no JSON object.")

    def _text(name: str) -> str:
        value = meta.get(name)
        return value if isinstance(value, str) else ""

    return BundledChild(
        summary=ChildSummary(
            conversation_id=_text("conversation_id"),
            parent_conversation_id=_text("parent_conversation_id"),
            title=_text("title"),
            preview=_text("preview"),
            last_modified_time=_text("last_modified_time"),
            agent_name=_text("agent_name"),
            status=_text("status"),
            killed=meta.get("killed") is True,
        ),
        created_time=_text("created_time"),
        git_branch=_text("git_branch"),
        nesting_depth=0,
        database=databases[0],
        brain_files=tuple(item for item in files if item.sidecar_kind == CHILD_BRAIN_FILE),
    )


def read_children(files: Iterable[NativePayloadFile], session_id: str) -> list[BundledChild]:

    """

    Read the child conversations of a bundle and hold every one of them to a parent inside it.


    Parameters
    ----------
    files : Iterable[NativePayloadFile]
        Native files of the bundle.
    session_id : str
        ID the session of the bundle had on the source machine.


    Returns
    -------
    children : list[BundledChild]
        Children with their nesting depth, a parent always before its children.


    Raises
    ------
    CorruptSessionError
        When a child is incomplete, has an ID in another form, shares one with another conversation, or
        does not descend from the session of the bundle.

    """

    folders: dict[str, list[NativePayloadFile]] = {}
    for item in files:
        if item.sidecar_kind in CHILD_KINDS:
            match = _CHILD_ARCNAME_RE.fullmatch(item.arcname)
            if match is None:
                raise CorruptSessionError(f"Child conversation file outside its folder: {item.arcname!r}")
            folders.setdefault(match.group(1), []).append(item)

    by_parent: dict[str, list[BundledChild]] = {}
    seen = {session_id}
    for name in sorted(folders, key=int):
        child = _read_child(folders[name])
        child_id = child.summary.conversation_id
        if not is_replaceable_id(child_id) or child_id in seen:
            raise CorruptSessionError(f"Child conversation ID {child_id!r} in this bundle is malformed or used twice.")
        seen.add(child_id)
        by_parent.setdefault(child.summary.parent_conversation_id, []).append(child)

    ordered: list[BundledChild] = []
    waiting = [(session_id, 0)]
    for parent_id, depth in waiting:
        for child in by_parent.pop(parent_id, ()):
            ordered.append(child._replace(nesting_depth=depth + 1))
            waiting.append((child.summary.conversation_id, depth + 1))
    if by_parent:
        # Whoever wrote the bundle can name any parent, and a stored session must never gain a run by it.
        raise CorruptSessionError(
            f"A child conversation in this bundle names the parent {min(by_parent)!r}, which the bundle does not hold."
        )
    return ordered


def name_family_anew(children: list[BundledChild], session_id: str, target_session_id: str) -> dict[str, str]:

    """

    Give every child conversation a fresh ID and pair the IDs of the whole family.


    Parameters
    ----------
    children : list[BundledChild]
        Children read from the bundle.
    session_id : str
        ID the session of the bundle had on the source machine.
    target_session_id : str
        ID the session is stored under here.


    Returns
    -------
    renamed : dict[str, str]
        New ID by old ID, empty without children, so that such a session is restored exactly as it was.


    Raises
    ------
    CorruptSessionError
        When the session has children and an ID in another form than Antigravity's own.

    """

    if not children:
        return {}
    if not is_replaceable_id(session_id):
        raise CorruptSessionError(f"Bundle session ID {session_id!r} is not in the form Antigravity gives its own IDs.")
    return {session_id: target_session_id, **{child.summary.conversation_id: str(uuid.uuid4()) for child in children}}


def rename_ids_in_database(conn: sqlite3.Connection, renamed: Mapping[str, str], max_bytes: int) -> None:

    """

    Replace the old conversation IDs of a family in every text and blob of a checked conversation database.


    Parameters
    ----------
    conn : sqlite3.Connection
        Open working copy whose schema was found to be plain.
    renamed : Mapping[str, str]
        New ID by old ID, all of one length.
    max_bytes : int
        Bound on the bytes read, since a column default can stand for far more than the file holds.


    Returns
    -------
    None.


    Raises
    ------
    CorruptSessionError
        When the stored values expand past `max_bytes`.

    """

    if not renamed:
        return
    new_ids = {old.encode(): new.encode() for old, new in renamed.items()}
    any_old = re.compile(b"|".join(re.escape(old) for old in new_ids))
    used = 0
    tables = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall()
    for (table,) in tables:
        quoted_table = table.replace('"', '""')
        for column in conn.execute(f'PRAGMA table_info("{quoted_table}")').fetchall():
            quoted = str(column[1]).replace('"', '""')
            changed: list[tuple[str | bytes, int]] = []
            for rowid, value in conn.execute(f'SELECT rowid, "{quoted}" FROM "{quoted_table}"'):  # noqa: S608  # quoted names of a plain schema
                if not isinstance(value, str | bytes):
                    continue
                raw = value.encode("utf-8", "surrogatepass") if isinstance(value, str) else value
                used += len(raw)
                if used > max_bytes:
                    raise CorruptSessionError("Bundled Antigravity DB values exceed the size limit.")
                swapped = any_old.sub(lambda match: new_ids[match.group()], raw)
                if swapped != raw:
                    changed.append((swapped.decode() if isinstance(value, str) else swapped, rowid))
            conn.executemany(f'UPDATE "{quoted_table}" SET "{quoted}" = ? WHERE rowid = ?', changed)  # noqa: S608  # quoted names of a plain schema
