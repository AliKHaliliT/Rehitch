import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal, cast

from rehitch.adapters.filesystem import read_bounded_bytes
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent, TodoItem
from rehitch.domain.schemas.provenance import ProvenanceRef

_TODO_STATUSES = frozenset({"pending", "in_progress", "completed", "cancelled"})
_TODO_PRIORITIES = frozenset({"high", "medium", "low"})


def _parse_todo_items(raw_items: object) -> tuple[TodoItem, ...]:
    if not isinstance(raw_items, list):
        return ()
    items: list[TodoItem] = []
    for idx, entry in enumerate(raw_items):
        if not isinstance(entry, Mapping):
            continue
        status_raw = str(entry.get("status", "pending"))
        status = cast(
            Literal["pending", "in_progress", "completed", "cancelled"],
            status_raw if status_raw in _TODO_STATUSES else "pending",
        )
        prio_raw = entry.get("priority")
        priority = (
            cast(Literal["high", "medium", "low"], prio_raw)
            if isinstance(prio_raw, str) and prio_raw in _TODO_PRIORITIES
            else None
        )
        content = str(entry.get("content", "")).strip()
        if content:
            items.append(
                TodoItem(
                    item_id=str(entry.get("id", f"todo-{idx + 1}")),
                    content=content,
                    status=status,
                    priority=priority,
                )
            )
    return tuple(items)


def _format_todo_markdown(items: tuple[TodoItem, ...]) -> str:
    lines = ["# Session Tasks"]
    for item in items:
        mark = "x" if item.status == "completed" else ("/" if item.status == "in_progress" else " ")
        lines.append(f"- [{mark}] ({item.status}) {item.content}")
    return "\n".join(lines)


def read_claude_todos_and_plans(
    claude_home: Path,
    session_id: str,
    records: Sequence[Mapping[str, object]],
    turn_index: int = 0,
) -> list[ArtifactSnapshotEvent]:

    """

    Read Claude task-list JSON files and referenced plans associated with `session_id`.


    Parameters
    ----------
    claude_home : Path
        Root Claude configuration directory (`~/.claude`).
    session_id : str
        Canonical Claude session identifier.
    records : Sequence[Mapping[str, object]]
        Parsed records inspected for plan file references.
    turn_index : int
        Turn index attached to sidecar artifact snapshots when emitted.


    Returns
    -------
    artifacts : list[ArtifactSnapshotEvent]
        Normalized `todo_list` and `plan` artifact snapshots discovered on disk.


    Raises
    ------
    None.

    """

    artifacts: list[ArtifactSnapshotEvent] = []
    todos_dir = claude_home / "todos"
    if todos_dir.is_dir():
        for todo_file in sorted(todos_dir.glob(f"{session_id}*.json")):
            raw_bytes, _ = read_bounded_bytes(todo_file, max_source_bytes=4_194_304)
            try:
                loaded = json.loads(raw_bytes.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            items = _parse_todo_items(loaded)
            if items:
                artifacts.append(
                    ArtifactSnapshotEvent(
                        artifact_kind="todo_list",
                        title=todo_file.name,
                        source_relpath=f"todos/{todo_file.name}",
                        content=_format_todo_markdown(items),
                        todo_items=items,
                        turn_index=turn_index,
                        provenance=ProvenanceRef(
                            source_harness="claude",
                            source_session_id=session_id,
                            record_index=0,
                            native_record_type="todo_json",
                        ),
                    )
                )

    plans_dir = claude_home / "plans"
    if plans_dir.is_dir():
        slug = _find_plan_slug(records)
        candidates = sorted(plans_dir.glob(f"{slug}.md")) if slug else sorted(plans_dir.glob(f"*{session_id}*.md"))
        for plan_file in candidates:
            raw_bytes, _ = read_bounded_bytes(plan_file, max_source_bytes=4_194_304)
            text = raw_bytes.decode("utf-8", errors="replace").strip()
            if text:
                artifacts.append(
                    ArtifactSnapshotEvent(
                        artifact_kind="plan",
                        title=plan_file.name,
                        source_relpath=f"plans/{plan_file.name}",
                        content=text,
                        turn_index=turn_index,
                        provenance=ProvenanceRef(
                            source_harness="claude",
                            source_session_id=session_id,
                            record_index=0,
                            native_record_type="plan_md",
                        ),
                    )
                )
    return artifacts


def _find_plan_slug(records: Sequence[Mapping[str, object]]) -> str | None:
    for rec in reversed(records):
        slug = rec.get("slug")
        if isinstance(slug, str) and slug.strip():
            return slug.strip()
    return None


def write_claude_todo_sidecar(
    claude_home: Path,
    target_session_id: str,
    items: tuple[TodoItem, ...],
    journal: ITransactionJournal,
) -> str | None:

    """

    Persist a native Claude Code task-list JSON sidecar for `target_session_id`.


    Parameters
    ----------
    claude_home : Path
        Destination Claude configuration directory.
    target_session_id : str
        Fresh UUIDv4 session identifier generated for the written session.
    items : tuple[TodoItem, ...]
        Normalized checklist items stored inside the native JSON sidecar.
    journal : ITransactionJournal
        Transaction journal performing exclusive creation with rollback support.


    Returns
    -------
    sidecar_path : str | None
        Written JSON file path, or `None` when `items` is empty.


    Raises
    ------
    None.

    """

    if not items:
        return None
    target_path = claude_home / "todos" / f"{target_session_id}-agent-{target_session_id}.json"
    payload = [
        {
            "id": item.item_id,
            "content": item.content,
            "status": item.status,
            "priority": item.priority or "medium",
        }
        for item in items
    ]
    journal.write_bytes_exclusive(
        str(target_path),
        json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"),
    )
    return str(target_path)
