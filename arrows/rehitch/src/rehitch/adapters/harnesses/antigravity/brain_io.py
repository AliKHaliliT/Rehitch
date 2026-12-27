import base64
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Literal

from rehitch.adapters.filesystem import is_safe_file_name, read_bounded_bytes
from rehitch.adapters.harnesses.antigravity.proto_wire import decode_fields, first_text
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.artifacts import ArtifactKind, ArtifactSnapshotEvent, TodoItem
from rehitch.domain.schemas.events import MediaAttachment
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.text import replace_lone_surrogates

_CHECKBOX_PATTERN = re.compile(r"^\s*[-*]\s+\[([ xX/-])\]\s+(.+)")
_RESOLVED_SUFFIX_RE = re.compile(r"\.resolved(?:\.(\d+))?$")
_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,96}$")
_UNSAFE_FILENAME_CHAR_RE = re.compile(r"[^A-Za-z0-9._-]")
_ATTACHMENT_MARKER_RE = re.compile(
    r'^\[rehitch-attachment\s+mime="([^"]+)"\s+file="([^"]+)"(?:\s+name="([^"]*)")?(?:\s+path="([^"]*)")?\]$'
)
_MIME_EXTENSIONS: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "application/pdf": ".pdf",
}
_ARTIFACT_FILES: tuple[tuple[str, ArtifactKind], ...] = (
    ("implementation_plan.md", "plan"),
    ("task.md", "task_checklist"),
    ("walkthrough.md", "walkthrough"),
)
IMPORTED_MEMORIES_FILE = "imported_memories.md"
_MAX_BRAIN_ARTIFACT_BYTES = 16_777_216
_MEDIA_FOLDER = ".tempmediaStorage"
_MIME_TYPE_RE = re.compile(r"[a-z]{1,20}/[A-Za-z0-9.+-]{1,100}")
_DEEPEST_MEDIA = 8


@dataclass(frozen=True, slots=True)
class StagedAttachment:

    """

    Decoded binary attachment queued for exclusive writes inside an Antigravity brain directory.

    """

    filename: str
    mime_type: str
    data_bytes: bytes
    display_name: str | None = None


def _safe_attachment_filename(attachment: MediaAttachment, index: int) -> str:
    ext = _MIME_EXTENSIONS.get(attachment.mime_type.lower(), ".bin")
    raw_name = Path(attachment.filename).name if attachment.filename else f"attachment{ext}"
    cleaned = _UNSAFE_FILENAME_CHAR_RE.sub("_", raw_name).strip("._") or "attachment"
    if "." not in cleaned:
        cleaned = f"{cleaned}{ext}"
    prefix = f"att-{index}-"
    max_tail = 80 - len(prefix)
    if len(cleaned) > max_tail:
        stem, dot, suffix = cleaned.rpartition(".")
        if dot and len(suffix) <= 10:
            cleaned = f"{stem[: max(1, max_tail - len(suffix) - 1)]}.{suffix}"
        else:
            cleaned = cleaned[:max_tail]
    return f"{prefix}{cleaned}"


def _decode_attachment_bytes(base64_data: str) -> bytes | None:
    payload = base64_data
    if payload.startswith("data:"):
        _, _, remainder = payload.partition(",")
        payload = remainder
    cleaned = "".join(payload.split())
    if not cleaned:
        return None
    padded = cleaned + ("=" * (-len(cleaned) % 4))
    try:
        return base64.b64decode(padded, validate=True)
    except ValueError:
        return None


def _escape_marker_attr(value: str) -> str:
    encodable = replace_lone_surrogates(value)
    return encodable.replace('"', "").replace("\r", " ").replace("\n", " ").strip()


def stage_attachment(
    attachment: MediaAttachment,
    index: int,
    attachments_dir: Path,
) -> tuple[StagedAttachment | None, str]:

    """

    Decode one media attachment for brain-directory materialization and render its step marker.


    Parameters
    ----------
    attachment : MediaAttachment
        Canonical inline binary media payload carried on a message or tool output.
    index : int
        Monotonic zero-based index keeping attachment filenames collision-free.
    attachments_dir : Path
        Target `<antigravity_home>/brain/<session_id>/attachments` directory path.


    Returns
    -------
    staged : tuple[StagedAttachment | None, str]
        Staged binary record (or `None` when base64 decoding fails) and marker line for the step.


    Raises
    ------
    None.

    """

    mime = _escape_marker_attr(attachment.mime_type or "application/octet-stream")
    display_name = _escape_marker_attr(attachment.filename or "")
    raw_bytes = _decode_attachment_bytes(attachment.base64_data)
    if raw_bytes is None:
        label = f"{mime} ({display_name})" if display_name else mime
        return None, f"[attachment omitted: {label}]"
    safe_name = _safe_attachment_filename(attachment, index)
    full_path = _escape_marker_attr(str(attachments_dir / safe_name))
    marker = (
        f'[rehitch-attachment mime="{mime}" file="{safe_name}" '
        f'name="{display_name}" path="{full_path}"]'
    )
    return (
        StagedAttachment(
            filename=safe_name,
            mime_type=attachment.mime_type,
            data_bytes=raw_bytes,
            display_name=attachment.filename,
        ),
        marker,
    )


def _load_confined_attachment(
    attachments_dir: Path | None,
    safe_name: str,
    mime_type: str,
    display_name: str,
) -> MediaAttachment | None:
    if attachments_dir is None or not _SAFE_FILENAME_RE.fullmatch(safe_name) or ".." in safe_name:
        return None
    candidate = attachments_dir / safe_name
    if not candidate.is_file() or candidate.is_symlink():
        return None
    try:
        resolved_root = attachments_dir.resolve()
        resolved_file = candidate.resolve()
        resolved_file.relative_to(resolved_root)
        raw_bytes, _ = read_bounded_bytes(
            resolved_file,
            max_source_bytes=_MAX_BRAIN_ARTIFACT_BYTES,
            reject_symlink=True,
        )
    except (OSError, ValueError, CorruptSessionError):
        return None
    return MediaAttachment(
        mime_type=mime_type,
        base64_data=base64.b64encode(raw_bytes).decode("ascii"),
        filename=display_name or None,
    )


def extract_antigravity_attachments(
    text: str,
    attachments_dir: Path | None,
) -> tuple[str, tuple[MediaAttachment, ...]]:

    """

    Extract rehitch attachment markers from Antigravity step text and reload materialized binaries.


    Parameters
    ----------
    text : str
        Step prose or tool output potentially containing `[rehitch-attachment ...]` marker lines.
    attachments_dir : Path | None
        Confined `<antigravity_home>/brain/<session_id>/attachments` directory holding binaries.


    Returns
    -------
    extracted : tuple[str, tuple[MediaAttachment, ...]]
        Cleaned text with restored marker lines removed and recovered `MediaAttachment` tuples.


    Raises
    ------
    None.

    """

    if "[rehitch-attachment " not in text:
        return text, ()
    kept_lines: list[str] = []
    recovered: list[MediaAttachment] = []
    for line in text.splitlines():
        match = _ATTACHMENT_MARKER_RE.match(line.strip())
        if match is None:
            kept_lines.append(line)
            continue
        mime_type, safe_name, display_name = match.group(1), match.group(2), match.group(3) or ""
        loaded = _load_confined_attachment(attachments_dir, safe_name, mime_type, display_name)
        if loaded is not None:
            recovered.append(loaded)
        else:
            label = f"{mime_type} ({display_name})" if display_name else mime_type
            kept_lines.append(f"[attachment omitted: {label}]")
    cleaned = "\n".join(kept_lines).strip()
    return cleaned, tuple(recovered)


def _find_media(raw: bytes, depth: int = 0) -> Iterator[tuple[str, str, str]]:
    # A picture is a message of its own, with its type first, its path in field 5, and its name in field 9.
    try:
        fields = decode_fields(raw)
    except CorruptSessionError:
        return
    mime, path = first_text(fields, 1), first_text(fields, 5)
    if mime and path and _MEDIA_FOLDER in path and _MIME_TYPE_RE.fullmatch(mime):
        yield mime, PureWindowsPath(path).name, first_text(fields, 9) or ""
        return
    for field in fields:
        if depth < _DEEPEST_MEDIA and isinstance(field.value, bytes) and _MEDIA_FOLDER.encode() in field.value:
            yield from _find_media(field.value, depth + 1)


def read_step_media(raw: bytes | None, brain_dirs: Sequence[Path]) -> tuple[list[str], tuple[MediaAttachment, ...]]:

    """

    Load the pictures and other media that a step refers to, which `agy` keeps in a hidden part of the brain folder.


    Parameters
    ----------
    raw : bytes | None
        Encoded content of the step.
    brain_dirs : Sequence[Path]
        Brain folders of the conversation. Only the name in a stored path counts, since the folder can have moved.


    Returns
    -------
    media : tuple[list[str], tuple[MediaAttachment, ...]]
        A note for each file that is gone, and the files that are there.


    Raises
    ------
    None.

    """

    if raw is None or _MEDIA_FOLDER.encode() not in raw:
        return [], ()
    notes: list[str] = []
    found: list[MediaAttachment] = []
    for mime, stored_name, shown_name in _find_media(raw):
        loads = (_load_confined_attachment(folder / _MEDIA_FOLDER, stored_name, mime, shown_name) for folder in brain_dirs)
        loaded = next((item for item in loads if item is not None), None)
        if loaded is not None:
            found.append(loaded)
        else:
            notes.append(f"[attachment omitted: {mime} ({shown_name or stored_name})]")
    return notes, tuple(found)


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


def find_brain_dirs(antigravity_cli_home: Path, antigravity_home: Path, session_id: str) -> list[Path]:

    """

    Find the brain folders of one conversation, the one `agy` uses first.


    Parameters
    ----------
    antigravity_cli_home : Path
        Antigravity CLI root (`~/.gemini/antigravity-cli`), where `agy` keeps the folder.
    antigravity_home : Path
        Antigravity app root (`~/.gemini/antigravity`), where the desktop editor does and earlier transfers did.
    session_id : str
        Session identifier; one that is no plain file name has no brain folder.


    Returns
    -------
    folders : list[Path]
        Existing folders, without symlinks.


    Raises
    ------
    None.

    """

    if not is_safe_file_name(session_id):
        return []
    folders = [home / "brain" / session_id for home in dict.fromkeys((antigravity_cli_home, antigravity_home))]
    return [folder for folder in folders if folder.is_dir() and not folder.is_symlink()]


def read_brain_artifacts(antigravity_home: Path, session_id: str) -> list[ArtifactSnapshotEvent]:

    """

    Read Markdown plan, checklist, and walkthrough artifacts from `<antigravity_home>/brain/<id>/`.


    Parameters
    ----------
    antigravity_home : Path
        Antigravity app root (`~/.gemini/antigravity`).
    session_id : str
        Session or brain directory identifier; one that is no plain file name has no brain folder.


    Returns
    -------
    artifacts : list[ArtifactSnapshotEvent]
        Parsed brain artifacts falling back to newest numeric `.resolved*` snapshots.


    Raises
    ------
    None.

    """

    if not is_safe_file_name(session_id):
        return []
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


def _render_memory_sections(memories: Sequence[MemorySnapshotEvent]) -> list[str]:
    return [f"## [{m.scope}] {m.title}\n\n{m.content.strip()}" for m in memories]


def add_missing_memories(existing: bytes, memories: Sequence[MemorySnapshotEvent]) -> bytes:

    """

    Append the memories an `imported_memories.md` does not hold yet, leaving what it holds as it is.


    Parameters
    ----------
    existing : bytes
        Content of the memory file a bundle brings along.
    memories : Sequence[MemorySnapshotEvent]
        Memory snapshots carried with the session.


    Returns
    -------
    content : bytes
        The same bytes when nothing is missing, otherwise the content followed by the missing sections.


    Raises
    ------
    None.

    """

    missing = [part for part in (text.encode() for text in _render_memory_sections(memories)) if part not in existing]
    return b"\n\n".join([existing.rstrip(), *missing]) + b"\n" if missing else existing


def write_brain_artifacts(
    brain_home: Path,
    target_session_id: str,
    artifacts: list[ArtifactSnapshotEvent],
    memories: list[MemorySnapshotEvent],
    sync_memories: bool,
    journal: ITransactionJournal,
    attachments: Sequence[StagedAttachment] = (),
) -> list[str]:

    """

    Materialize latest brain Markdown artifacts, memories, and binary attachments atomically.


    Parameters
    ----------
    brain_home : Path
        Root whose `brain` folder receives the files, `~/.gemini/antigravity-cli` for a session of `agy`.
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
    attachments : Sequence[StagedAttachment]
        Decoded binary attachments written under `brain/<target_session_id>/attachments/`.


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
        sections = _render_memory_sections(memories)
        latest_by_name[IMPORTED_MEMORIES_FILE] = "# Imported Memories\n\n" + "\n\n".join(sections) + "\n"

    brain_dir = brain_home / "brain" / target_session_id
    sidecars: list[str] = []
    for filename, text in latest_by_name.items():
        path = brain_dir / filename
        journal.write_bytes_exclusive(str(path), text.encode("utf-8"))
        sidecars.append(str(path))
    if attachments:
        attachments_dir = brain_dir / "attachments"
        for item in attachments:
            att_path = attachments_dir / item.filename
            journal.write_bytes_exclusive(str(att_path), item.data_bytes)
            sidecars.append(str(att_path))
    return sidecars
