import glob
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal, cast

from rehitch.adapters.filesystem import is_safe_file_name, read_bounded_bytes
from rehitch.core.json_text import load_json
from rehitch.core.paths import names_network_path
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent, TodoItem
from rehitch.domain.schemas.provenance import ProvenanceRef

_TODO_STATUSES = frozenset({"pending", "in_progress", "completed", "cancelled"})
_TODO_PRIORITIES = frozenset({"high", "medium", "low"})
_PLAN_FILE_TOOLS = frozenset({"Write", "Edit", "Read", "MultiEdit", "ExitPlanMode"})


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
    mark_map = {"completed": "x", "in_progress": "/", "cancelled": "-", "pending": " "}
    for item in items:
        mark = mark_map.get(item.status, " ")
        lines.append(f"- [{mark}] ({item.status}) {item.content}")
    return "\n".join(lines)


def _path_inside_dir(candidate: Path, base_dir: Path) -> bool:
    try:
        resolved_base = base_dir.resolve()
        resolved_cand = candidate.resolve()
    except OSError:
        return False
    return resolved_cand.is_relative_to(resolved_base) and resolved_cand != resolved_base


def _extract_transcript_plan_refs(
    records: Sequence[Mapping[str, object]],
    plans_dir: Path,
) -> tuple[list[Path], list[str]]:
    referenced_paths: list[Path] = []
    inline_plans: list[str] = []
    for rec in records:
        tur = rec.get("toolUseResult")
        if isinstance(tur, Mapping):
            fp = tur.get("filePath")
            if isinstance(fp, str) and fp.strip():
                _maybe_add_plan_path(fp.strip(), plans_dir, referenced_paths)
        msg = rec.get("message")
        if not isinstance(msg, Mapping):
            continue
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        _scan_plan_blocks(content, plans_dir, referenced_paths, inline_plans)
    return referenced_paths, inline_plans


def _maybe_add_plan_path(raw_path: str, plans_dir: Path, out: list[Path]) -> None:
    cand = Path(raw_path)
    # The transcript chose this path, and asking whether a network path is a file already connects.
    if names_network_path(raw_path) and (".." in cand.parts or not cand.is_relative_to(plans_dir)):
        return
    if cand.suffix == ".md" and cand.is_file() and _path_inside_dir(cand, plans_dir):
        out.append(cand)


def _scan_plan_blocks(
    content: list[object],
    plans_dir: Path,
    referenced_paths: list[Path],
    inline_plans: list[str],
) -> None:
    for block in content:
        if not isinstance(block, Mapping) or block.get("type") != "tool_use":
            continue
        name = block.get("name")
        raw_input = block.get("input")
        if not isinstance(name, str) or name not in _PLAN_FILE_TOOLS or not isinstance(raw_input, Mapping):
            continue
        if name == "ExitPlanMode":
            plan_text = raw_input.get("plan")
            if isinstance(plan_text, str) and plan_text.strip():
                inline_plans.append(plan_text.strip())
        for key in ("file_path", "path", "plan_path"):
            fp = raw_input.get(key)
            if isinstance(fp, str) and fp.strip():
                _maybe_add_plan_path(fp.strip(), plans_dir, referenced_paths)


def _collect_todo_artifacts(
    claude_home: Path,
    session_id: str,
    turn_index: int,
) -> list[ArtifactSnapshotEvent]:
    artifacts: list[ArtifactSnapshotEvent] = []
    todos_dir = claude_home / "todos"
    if not todos_dir.is_dir() or not is_safe_file_name(session_id):
        return artifacts
    escaped_id = glob.escape(session_id)
    for todo_file in sorted(todos_dir.glob(f"{escaped_id}*.json")):
        try:
            raw_bytes, _ = read_bounded_bytes(todo_file, max_source_bytes=4_194_304)
            loaded = load_json(raw_bytes.decode("utf-8"))
        except (CorruptSessionError, UnicodeDecodeError, json.JSONDecodeError):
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
    return artifacts


def _read_plan_file_artifact(
    plan_file: Path,
    plans_dir: Path,
    session_id: str,
    turn_index: int,
    seen_paths: set[Path],
    seen_bodies: set[str],
) -> ArtifactSnapshotEvent | None:
    try:
        resolved = plan_file.resolve()
    except OSError:
        return None
    if resolved in seen_paths or (plans_dir.is_dir() and not _path_inside_dir(plan_file, plans_dir)):
        return None
    seen_paths.add(resolved)
    try:
        raw_bytes, _ = read_bounded_bytes(plan_file, max_source_bytes=4_194_304)
    except CorruptSessionError:
        return None
    text = raw_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text or text in seen_bodies:
        return None
    seen_bodies.add(text)
    return ArtifactSnapshotEvent(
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


def _collect_plan_artifacts(
    claude_home: Path,
    session_id: str,
    records: Sequence[Mapping[str, object]],
    turn_index: int,
) -> list[ArtifactSnapshotEvent]:
    artifacts: list[ArtifactSnapshotEvent] = []
    plans_dir = claude_home / "plans"
    ref_paths, inline_plans = _extract_transcript_plan_refs(records, plans_dir)

    candidates: list[Path] = list(ref_paths)
    if plans_dir.is_dir():
        slug = find_plan_slug(records)
        if slug and is_safe_file_name(slug):
            candidates.extend(sorted(plans_dir.glob(f"{glob.escape(slug)}.md")))
        elif is_safe_file_name(session_id):
            candidates.extend(sorted(plans_dir.glob(f"*{glob.escape(session_id)}*.md")))

    seen_paths: set[Path] = set()
    seen_bodies: set[str] = set()
    for plan_file in candidates:
        art = _read_plan_file_artifact(plan_file, plans_dir, session_id, turn_index, seen_paths, seen_bodies)
        if art is not None:
            artifacts.append(art)

    for plan_text in inline_plans:
        if plan_text not in seen_bodies:
            seen_bodies.add(plan_text)
            artifacts.append(
                ArtifactSnapshotEvent(
                    artifact_kind="plan",
                    title="ExitPlanMode Plan",
                    source_relpath="ExitPlanMode",
                    content=plan_text,
                    turn_index=turn_index,
                    provenance=ProvenanceRef(
                        source_harness="claude",
                        source_session_id=session_id,
                        record_index=0,
                        native_record_type="exit_plan_mode",
                    ),
                )
            )
    return artifacts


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
        Parsed records inspected for `ExitPlanMode` and plan file references.
    turn_index : int
        Turn index attached to sidecar artifact snapshots when emitted.


    Returns
    -------
    artifacts : list[ArtifactSnapshotEvent]
        Normalized `todo_list` and `plan` artifact snapshots discovered on disk or inline.


    Raises
    ------
    None.

    """

    todos = _collect_todo_artifacts(claude_home, session_id, turn_index)
    plans = _collect_plan_artifacts(claude_home, session_id, records, turn_index)
    return [*todos, *plans]


def find_plan_slug(records: Sequence[Mapping[str, object]]) -> str | None:

    """

    Return the name under which a Claude transcript keeps its current plan.


    Parameters
    ----------
    records : Sequence[Mapping[str, object]]
        Parsed transcript records.


    Returns
    -------
    slug : str | None
        Name of the plan file without its extension, or `None` when no record has one.


    Raises
    ------
    None.

    """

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
            "status": "completed" if item.status == "cancelled" else item.status,
            "priority": item.priority or "medium",
        }
        for item in items
    ]
    journal.write_bytes_exclusive(
        str(target_path),
        json.dumps(payload, indent=2, ensure_ascii=False).encode("utf-8"),
    )
    return str(target_path)
