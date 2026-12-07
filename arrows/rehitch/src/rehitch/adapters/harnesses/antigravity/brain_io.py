import re
from pathlib import Path
from typing import Literal

from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.artifacts import ArtifactKind, ArtifactSnapshotEvent, TodoItem
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import ProvenanceRef

_CHECKBOX_PATTERN = re.compile(r"^\s*[-*]\s+\[([ xX/])\]\s+(.+?)\s*$")
_ARTIFACT_FILES: tuple[tuple[str, ArtifactKind], ...] = (
    ("implementation_plan.md", "plan"),
    ("task.md", "task_checklist"),
    ("walkthrough.md", "walkthrough"),
)


def _parse_task_markdown(content: str) -> tuple[TodoItem, ...]:
    items: list[TodoItem] = []
    for idx, line in enumerate(content.splitlines()):
        match = _CHECKBOX_PATTERN.match(line)
        if match is None:
            continue
        mark = match.group(1).lower()
        status: Literal["pending", "in_progress", "completed"] = (
            "completed" if mark == "x" else "in_progress" if mark == "/" else "pending"
        )
        items.append(
            TodoItem(
                item_id=str(idx + 1),
                content=match.group(2).strip(),
                status=status,
            )
        )
    return tuple(items)


def _resolve_brain_artifact_path(brain_dir: Path, filename: str) -> Path | None:
    direct = brain_dir / filename
    if direct.is_file():
        return direct
    candidates = sorted(
        (p for p in brain_dir.glob(f"{filename}.resolved*") if p.is_file()),
        key=lambda p: p.name,
        reverse=True,
    )
    return candidates[0] if candidates else None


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
        Parsed brain artifacts falling back to newest `.resolved*` snapshots.


    Raises
    ------
    None.

    """

    brain_dir = antigravity_home / "brain" / session_id
    if not brain_dir.is_dir():
        return []

    events: list[ArtifactSnapshotEvent] = []
    for rec_idx, (filename, art_kind) in enumerate(_ARTIFACT_FILES):
        resolved = _resolve_brain_artifact_path(brain_dir, filename)
        if resolved is None:
            continue
        try:
            content = resolved.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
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
    if not event.todo_items:
        return event.content
    lines = ["# Task Checklist", ""]
    for item in event.todo_items:
        marker = "x" if item.status == "completed" else "/" if item.status == "in_progress" else " "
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

    Materialize latest brain Markdown artifacts and optional imported memories atomically.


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
        Whether to write `imported_memories.md` inside the target brain directory.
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

    latest_by_name: dict[str, str] = {}
    for art in artifacts:
        if art.artifact_kind == "plan":
            latest_by_name["implementation_plan.md"] = art.content.rstrip() + "\n"
        elif art.artifact_kind in {"task_checklist", "todo_list"}:
            latest_by_name["task.md"] = _render_task_markdown(art)
        elif art.artifact_kind == "walkthrough":
            latest_by_name["walkthrough.md"] = art.content.rstrip() + "\n"

    if sync_memories and memories:
        sections = [f"## [{m.scope}] {m.title}\n\n{m.content.strip()}" for m in memories]
        latest_by_name["imported_memories.md"] = "# Imported Memories\n\n" + "\n\n".join(sections) + "\n"

    brain_dir = antigravity_home / "brain" / target_session_id
    sidecars: list[str] = []
    for filename, text in latest_by_name.items():
        path = brain_dir / filename
        journal.write_bytes_exclusive(str(path), text.encode("utf-8"))
        sidecars.append(str(path))
    return sidecars
