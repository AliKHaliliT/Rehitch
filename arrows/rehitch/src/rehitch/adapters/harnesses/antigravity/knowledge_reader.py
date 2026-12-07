import json
from collections.abc import Mapping
from pathlib import Path

from rehitch.adapters.filesystem import file_uri_to_path
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import ProvenanceRef


def _reference_matches_cwd(meta: Mapping[str, object], cwd: str | None) -> bool:
    if not cwd:
        return True
    cwd_norm = cwd.rstrip("/\\")
    cwd_name = Path(cwd_norm).name.lower()
    refs = meta.get("references")
    if not isinstance(refs, list):
        return False
    for ref in refs:
        if not isinstance(ref, Mapping):
            continue
        raw = str(ref.get("uri") or ref.get("value") or ref.get("path") or "").strip()
        if not raw:
            continue
        candidate = file_uri_to_path(raw) if raw.startswith("file://") else raw
        cand_norm = candidate.rstrip("/\\")
        if cand_norm == cwd_norm or cand_norm.startswith(cwd_norm):
            return True
        if cwd_name and cwd_name in cand_norm.lower():
            return True
    return False


def _read_knowledge_entry(
    entry_dir: Path,
    cwd: str | None,
    session_id: str,
    record_index: int,
) -> MemorySnapshotEvent | None:
    meta_path = entry_dir / "metadata.json"
    if not meta_path.is_file():
        return None
    try:
        raw_meta = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw_meta, Mapping) or not _reference_matches_cwd(raw_meta, cwd):
        return None

    title = str(raw_meta.get("title") or entry_dir.name).strip()
    summary = str(raw_meta.get("summary") or "").strip()
    chunks: list[str] = [summary] if summary else []
    artifacts_dir = entry_dir / "artifacts"
    if artifacts_dir.is_dir():
        for md_file in sorted(artifacts_dir.glob("*.md")):
            try:
                body = md_file.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                continue
            if body:
                chunks.append(f"### {md_file.stem}\n{body}")
    content = "\n\n".join(chunks).strip()
    if not content:
        return None

    updated_at = raw_meta.get("updated_at") or raw_meta.get("created_at")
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

    knowledge_root = antigravity_home / "knowledge"
    if not knowledge_root.is_dir():
        return []
    memories: list[MemorySnapshotEvent] = []
    for idx, entry in enumerate(sorted(knowledge_root.iterdir(), key=lambda p: p.name)):
        if not entry.is_dir():
            continue
        item = _read_knowledge_entry(entry, cwd, session_id, idx)
        if item is not None:
            memories.append(item)
    return memories
