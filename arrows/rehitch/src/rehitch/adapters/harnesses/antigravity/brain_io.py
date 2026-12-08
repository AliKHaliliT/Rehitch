import re
from pathlib import Path
from typing import Literal

from rehitch.adapters.filesystem import read_bounded_bytes
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.artifacts import ArtifactKind, ArtifactSnapshotEvent, TodoItem
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import ProvenanceRef

_CHECKBOX_PATTERN = re.compile(r"^\s*[-*]\s+\[([ xX/-])\]\s+(.+?)\s*$")
_RESOLVED_SUFFIX_RE = re.compile(r"\.resolved(?:\.(\d+))?$")
_ARTIFACT_FILES: tuple[tuple[str, ArtifactKind], ...] = (
    ("implementation_plan.md", "plan"),
    ("task.md", "task_checklist"),
    ("walkthrough.md", "walkthrough"),
)
_MAX_BRAIN_ARTIFACT_BYTES = 16_777_216


def _parse_task_markdown(content: str) -> tuple[TodoItem, ...]:
    items: list[TodoItem] = []
    for idx, line in enumerate(content.splitlines()):
        match = _CHECKBOX_PATTERN.match(line)
        if match is None:
            continue
        mark = match.group(1).lower()
        status: Literal["pending", "in_progress", "completed", "cancelled"] = (
            "completed"
            if mark == "x"
            else "in_progress"
            if mark == "/"
            else "cancelled"
            if mark == "-"
            else "pending"
        )
        items.append(
            TodoItem(
                item_id=str(idx + 1),
                content=match.group(2).strip(),
                status=status,
            )
        )
    return tuple(items)


def _resolved_sort_key(path: Path, filename: str) -> tuple[int, int, str]:
    suffix = path.name[len(filename) :]
    match = _RESOLVED_SUFFIX_RE.fullmatch(suffix)
    if match is None:
        return (-1, -1, path.name)
    if match.group(1) is not None:
        return (1, int(match.group(1)), path.name)
    return (0, 0, path.name)


def _resolve_brain_artifact_path(brain_dir: Path, filename: str) -> Path | None:
    direct = brain_dir / filename
    if direct.is_file() and not direct.is_symlink():
        return direct
    candidates: list[Path] = []
    for p in brain_dir.glob(f"{filename}.resolved*"):
        if not p.is_file() or p.is_symlink():
            continue
        if p.name.endswith(".json"):
            continue
        if _RESOLVED_SUFFIX_RE.fullmatch(p.name[len(filename) :]):
            candidates.append(p)
    if not candidates:
        return None
    candidates.sort(key=lambda p: _resolved_sort_key(p, filename), reverse=True)
    return candidates[0]


def read_brain_artifacts(antigravity_home: Path, session_id: str) -> list[ArtifactSnapshotEvent]:

    """

    Read Markdown plan, checklist, and walkthrough artifacts from `<antigravity_home>/brain/<id>/`.


    Parameters
    ----------
    antigravity_home : Path
        Antigravity app root (`~/.gemini/antigravity`).
    session_id : str
        Session or brain directory identifier.


    Returns
    -------
    artifacts : list[ArtifactSnapshotEvent]
        Parsed brain artifacts falling back to newest numeric `.resolved*` snapshots.


    Raises
    ------
    None.

    """

    brain_dir = antigravity_home / "brain" / session_id
    if not brain_dir.is_dir() or brain_dir.is_symlink():
        return []

    events: list[ArtifactSnapshotEvent] = []
    for rec_idx, (filename, art_kind) in enumerate(_ARTIFACT_FILES):
        resolved = _resolve_brain_artifact_path(brain_dir, filename)
        if resolved is None:
            continue
        try:
            raw_bytes, _ = read_bounded_bytes(
                resolved,
                max_source_bytes=_MAX_BRAIN_ARTIFACT_BYTES,
                reject_symlink=True,
            )
            content = raw_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n").strip()
        except CorruptSessionError:
            continue
        if not content:
            continue
        todo_items = _parse_task_markdown(content) if art_kind == "task_checklist" else ()
        events.append(
            ArtifactSnapshotEvent(
                artifact_kind=art_kind,
                title=filename,
                source_relpath=f"brain/{session_id}/{resolved.name}",
                content=content,
                todo_items=todo_items,
                turn_index=0,
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=session_id,
                    record_index=rec_idx,
                    native_record_type=f"brain_{art_kind}",
                ),
            )
        )
    return events


def _render_task_markdown(event: ArtifactSnapshotEvent) -> str:
    if event.content.strip() and (
        not event.todo_items or any(_CHECKBOX_PATTERN.match(ln) for ln in event.content.splitlines())
    ):
        return event.content.rstrip() + "\n"
    if not event.todo_items:
        return event.content
    lines = ["# Task Checklist", ""]
    for item in event.todo_items:
        marker = (
            "x"
            if item.status == "completed"
            else "/"
            if item.status == "in_progress"
            else "-"
            if item.status == "cancelled"
            else " "
        )
        lines.append(f"- [{marker}] {item.content}")
    return "\n".join(lines) + "\n"


def write_brain_artifacts(
    antigravity_home: Path,
    target_session_id: str,
    artifacts: list[ArtifactSnapshotEvent],
    memories: list[MemorySnapshotEvent],
    sync_memories: bool,
    journal: ITransactionJournal,
) -> list[str]:

    """

    Materialize latest brain Markdown artifacts and session-scoped imported memories atomically.


    Parameters
    ----------
    antigravity_home : Path
        Antigravity app root (`~/.gemini/antigravity`).
    target_session_id : str
        Newly assigned target conversation UUID.
    artifacts : list[ArtifactSnapshotEvent]
        Domain artifact snapshots emitted in the session.
    memories : list[MemorySnapshotEvent]
        Memory snapshots carried with the session.
    sync_memories : bool
        Retained for caller parity; session-scoped `imported_memories.md` is materialized whenever memories exist.
    journal : ITransactionJournal
        Transactional filesystem journal handling creation and rollback.


    Returns
    -------
    written_paths : list[str]
        List of created or updated brain sidecar file paths.


    Raises
    ------
    None.

    """

    _ = sync_memories
    latest_by_name: dict[str, str] = {}
    for art in artifacts:
        if art.artifact_kind == "plan":
            latest_by_name["implementation_plan.md"] = art.content.rstrip() + "\n"
        elif art.artifact_kind in {"task_checklist", "todo_list"}:
            latest_by_name["task.md"] = _render_task_markdown(art)
        elif art.artifact_kind == "walkthrough":
            latest_by_name["walkthrough.md"] = art.content.rstrip() + "\n"

    if memories:
        sections = [f"## [{m.scope}] {m.title}\n\n{m.content.strip()}" for m in memories]
        latest_by_name["imported_memories.md"] = "# Imported Memories\n\n" + "\n\n".join(sections) + "\n"

    brain_dir = antigravity_home / "brain" / target_session_id
    sidecars: list[str] = []
    for filename, text in latest_by_name.items():
        path = brain_dir / filename
        journal.write_bytes_exclusive(str(path), text.encode("utf-8"))
        sidecars.append(str(path))
    return sidecars
