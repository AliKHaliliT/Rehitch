import json
import os
from collections.abc import Mapping
from pathlib import Path

from rehitch.adapters.filesystem import (
    file_uri_to_path,
    is_absolute_anywhere,
    names_project_place,
    normalize_cwd_path,
    read_bounded_bytes,
)
from rehitch.core.json_text import load_json
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import ProvenanceRef

_MAX_KNOWLEDGE_BYTES = 4_194_304


def _path_segments_lower(path_str: str) -> tuple[str, ...]:
    normalized = path_str.replace("\\", "/").strip("/")
    return tuple(seg.lower() for seg in normalized.split("/") if seg)


def _place_matches_cwd(place: str, cwd_norm: str) -> bool:
    place_norm = normalize_cwd_path(place)
    if os.name == "nt":
        place_norm, cwd_norm = place_norm.lower(), cwd_norm.lower()
    return (
        place_norm == cwd_norm
        or place_norm.startswith((cwd_norm + "/", cwd_norm + "\\"))
        or cwd_norm.startswith((place_norm + "/", place_norm + "\\"))
    )


def _reference_matches_cwd(meta: Mapping[str, object], cwd: str | None) -> bool:
    if not cwd:
        return False
    cwd_norm = normalize_cwd_path(cwd)
    if not cwd_norm:
        return False
    cwd_segs = _path_segments_lower(cwd_norm)
    cwd_name = cwd_segs[-1] if cwd_segs else ""
    refs = meta.get("references")
    if not isinstance(refs, list):
        return False
    candidates: list[str] = []
    for ref in refs:
        raw = ""
        if isinstance(ref, str):
            raw = ref.strip()
        elif isinstance(ref, Mapping):
            raw = str(ref.get("uri") or ref.get("value") or ref.get("path") or "").strip()
        if not raw:
            continue
        candidates.append(file_uri_to_path(raw))
    places = [candidate for candidate in candidates if is_absolute_anywhere(candidate)]
    if any(_place_matches_cwd(place, cwd_norm) for place in places):
        return True
    # A path says which project is meant, so a folder name counts only when no reference has one.
    if len(cwd_name) < 3 or any(names_project_place(place) for place in places):
        return False
    return any(_path_segments_lower(name)[-1:] == (cwd_name,) for name in candidates if name not in places)


def _read_knowledge_entry(
    entry_dir: Path,
    cwd: str | None,
    session_id: str,
    record_index: int,
) -> MemorySnapshotEvent | None:
    meta_path = entry_dir / "metadata.json"
    if not meta_path.is_file() or meta_path.is_symlink():
        return None
    try:
        raw_bytes, _ = read_bounded_bytes(meta_path, max_source_bytes=_MAX_KNOWLEDGE_BYTES, reject_symlink=True)
        raw_meta = load_json(raw_bytes.decode("utf-8", errors="replace"))
    except (CorruptSessionError, json.JSONDecodeError):
        return None
    if not isinstance(raw_meta, Mapping) or not _reference_matches_cwd(raw_meta, cwd):
        return None

    title = str(raw_meta.get("title") or entry_dir.name).strip()
    summary = str(raw_meta.get("summary") or "").strip()
    chunks: list[str] = [summary] if summary else []
    artifacts_dir = entry_dir / "artifacts"
    if artifacts_dir.is_dir() and not artifacts_dir.is_symlink():
        for md_file in sorted(artifacts_dir.rglob("*.md")):
            if not md_file.is_file() or md_file.is_symlink():
                continue
            try:
                md_bytes, _ = read_bounded_bytes(
                    md_file,
                    max_source_bytes=_MAX_KNOWLEDGE_BYTES,
                    reject_symlink=True,
                )
                body = md_bytes.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n").strip()
            except CorruptSessionError:
                continue
            if body:
                chunks.append(f"### {md_file.stem}\n{body}")
    content = "\n\n".join(chunks).strip()
    if not content:
        return None

    updated_at = (
        raw_meta.get("updated_at")
        or raw_meta.get("updatedAt")
        or raw_meta.get("created_at")
        or raw_meta.get("createdAt")
    )
    return MemorySnapshotEvent(
        scope="project",
        category="knowledge_item",
        title=title,
        content=content,
        source_path=str(meta_path),
        timestamp=str(updated_at) if isinstance(updated_at, str) else None,
        turn_index=0,
        provenance=ProvenanceRef(
            source_harness="antigravity",
            source_session_id=session_id,
            record_index=record_index,
            native_record_type="knowledge_item",
            native_id=entry_dir.name,
        ),
    )


def read_knowledge_memories(
    antigravity_home: Path,
    cwd: str | None,
    session_id: str,
) -> list[MemorySnapshotEvent]:

    """

    Read-only loader for `<antigravity_home>/knowledge/*` items referenced by `cwd`.


    Parameters
    ----------
    antigravity_home : Path
        Antigravity app root (`~/.gemini/antigravity`).
    cwd : str | None
        Workspace working directory path matched against item references.
    session_id : str
        Parent Antigravity session identifier for provenance attribution.


    Returns
    -------
    memories : list[MemorySnapshotEvent]
        Matched project-scoped knowledge items in sorted slug order.


    Raises
    ------
    None.

    """

    if not cwd:
        return []
    knowledge_root = antigravity_home / "knowledge"
    if not knowledge_root.is_dir() or knowledge_root.is_symlink():
        return []
    memories: list[MemorySnapshotEvent] = []
    for idx, entry in enumerate(sorted(knowledge_root.iterdir(), key=lambda p: p.name)):
        if not entry.is_dir() or entry.is_symlink():
            continue
        item = _read_knowledge_entry(entry, cwd, session_id, idx)
        if item is not None:
            memories.append(item)
    return memories
