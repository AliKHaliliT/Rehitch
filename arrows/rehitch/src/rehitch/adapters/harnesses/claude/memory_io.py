import re
from collections.abc import Sequence
from pathlib import Path

from rehitch.adapters.filesystem import (
    claude_project_slug,
    drop_memory_fences,
    paths_match,
    read_bounded_bytes,
    read_text_to_extend,
)
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.memories import MemoryCategory, MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId, ProvenanceRef

# The blank lines after the opening one are never given back, since a header that starts earlier ends nowhere else.
_FRONTMATTER_RE = re.compile(r"^---(?>\s*\r?\n)(.*?)\r?\n---\s*(?:\r?\n(.*))?$", re.DOTALL)
_EMPTY_FRONTMATTER_RE = re.compile(r"^---\s*\r?\n---\s*(?:\r?\n(.*))?$", re.DOTALL)
_VALID_CATEGORIES = frozenset({"user", "feedback", "project", "reference", "knowledge_item"})
_TRUNCATION_NOTICE = "... [truncated by rehitch to preserve Claude 200-line memory limit]"


def _strip_yaml_quotes(value: str) -> str:
    cleaned = value.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in {"'", '"'}:
        return cleaned[1:-1].strip()
    return cleaned


def _parse_frontmatter(cleaned: str, default_title: str) -> tuple[MemoryCategory, str, str]:
    category: MemoryCategory = "project"
    title = default_title
    empty_match = _EMPTY_FRONTMATTER_RE.match(cleaned)
    if empty_match is not None:
        return category, title, (empty_match.group(1) or "").strip()
    fm_match = _FRONTMATTER_RE.match(cleaned)
    if fm_match is None:
        return category, title, cleaned
    header, body = fm_match.group(1), (fm_match.group(2) or "").strip()
    seen_top_type = False
    seen_top_name = False
    for line in header.splitlines():
        stripped_line = line.strip()
        is_indented = len(line) > len(line.lstrip(" \t"))
        if stripped_line.startswith("type:") and (not is_indented or not seen_top_type):
            raw_cat = _strip_yaml_quotes(stripped_line.split(":", 1)[1])
            if raw_cat in _VALID_CATEGORIES:
                category = raw_cat  # type: ignore[assignment]
                if not is_indented:
                    seen_top_type = True
        elif stripped_line.startswith("name:") and (not is_indented or not seen_top_name):
            parsed_name = _strip_yaml_quotes(stripped_line.split(":", 1)[1])
            if parsed_name:
                title = parsed_name
                if not is_indented:
                    seen_top_name = True
    return category, title, body


def _parse_memory_file(path: Path, session_id: str) -> MemorySnapshotEvent | None:
    try:
        raw, _ = read_bounded_bytes(path, max_source_bytes=1_048_576)
    except CorruptSessionError:
        return None
    text = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    cleaned = drop_memory_fences(text).strip()
    if not cleaned:
        return None
    category, title, body = _parse_frontmatter(cleaned, path.name)
    if not body:
        return None
    return MemorySnapshotEvent(
        scope="topic" if path.name != "MEMORY.md" else "project",
        category=category,
        title=title,
        content=body,
        source_path=str(path),
        turn_index=0,
        provenance=ProvenanceRef(
            source_harness="claude",
            source_session_id=session_id,
            record_index=0,
            native_record_type="memory_markdown",
        ),
    )


def read_claude_memories(
    claude_home: Path,
    cwd: str | None,
    session_id: str,
    memory_dir: Path | None = None,
) -> list[MemorySnapshotEvent]:

    """

    Read Claude project `MEMORY.md` and topic Markdown files for `cwd`.


    Parameters
    ----------
    claude_home : Path
        Root Claude configuration directory (`~/.claude`).
    cwd : str | None
        Workspace directory mapped via `claude_project_slug`.
    session_id : str
        Parent Claude session identifier recorded in provenance.
    memory_dir : Path | None
        Optional explicit project memory directory checked before `claude_project_slug(cwd)`.


    Returns
    -------
    memories : list[MemorySnapshotEvent]
        Discovered project and topic memory entries outside managed sync fences.


    Raises
    ------
    None.

    """

    mem_dir = memory_dir if (memory_dir is not None and memory_dir.is_dir()) else None
    if mem_dir is None:
        if not cwd:
            return []
        candidate = claude_home / "projects" / claude_project_slug(cwd) / "memory"
        if not candidate.is_dir():
            return []
        mem_dir = candidate
    items: list[MemorySnapshotEvent] = []
    for md_file in sorted(mem_dir.glob("*.md")):
        parsed = _parse_memory_file(md_file, session_id)
        if parsed is not None:
            items.append(parsed)
    return items


def _fit_fence_lines(
    entry_lines: list[str],
    avail_lines: int,
    prefix: str,
    header: str,
    footer: str,
    max_bytes: int,
) -> str | None:
    if avail_lines <= 0:
        return None
    truncated = len(entry_lines) > avail_lines
    kept = (
        [*entry_lines[: max(0, avail_lines - 1)], _TRUNCATION_NOTICE]
        if truncated
        else list(entry_lines)
    )
    while kept:
        body = "\n".join(kept)
        candidate = f"{prefix}{header}\n{body}\n{footer}\n"
        if len(candidate.encode("utf-8")) <= max_bytes:
            return candidate
        if kept[-1] == _TRUNCATION_NOTICE and len(kept) > 1:
            kept = [*kept[:-2], _TRUNCATION_NOTICE]
        elif kept[-1] != _TRUNCATION_NOTICE:
            kept = [*kept[:-1], _TRUNCATION_NOTICE]
        else:
            break
    minimal = f"{prefix}{header}\n{_TRUNCATION_NOTICE}\n{footer}\n"
    if len(minimal.encode("utf-8")) <= max_bytes:
        return minimal
    return None


def _compose_bounded_memory(
    existing_notes: str,
    entries_text: str,
    source_harness: HarnessId,
    max_lines: int = 195,
    max_bytes: int = 24_000,
) -> str | None:
    prefix = f"{existing_notes}\n\n" if existing_notes else ""
    existing_line_count = len(existing_notes.splitlines()) + (1 if existing_notes else 0)
    avail_lines = max_lines - existing_line_count - 2
    header = f"<!-- rehitch:begin source={source_harness} -->"
    footer = "<!-- rehitch:end -->"
    return _fit_fence_lines(
        entries_text.splitlines(),
        avail_lines=avail_lines,
        prefix=prefix,
        header=header,
        footer=footer,
        max_bytes=max_bytes,
    )


def sync_claude_memory_file(
    claude_home: Path,
    cwd: str | None,
    source_harness: HarnessId,
    memories: Sequence[MemorySnapshotEvent],
    journal: ITransactionJournal,
) -> str | None:

    """

    Write transferred memories into Claude's fenced section inside `MEMORY.md` within auto-load limits.


    Parameters
    ----------
    claude_home : Path
        Destination Claude configuration directory.
    cwd : str | None
        Workspace working directory selecting `<project>/memory/MEMORY.md`.
    source_harness : HarnessId
        Source harness identifier written on the fence marker.
    memories : Sequence[MemorySnapshotEvent]
        Carried memory snapshots to merge into the fenced block.
    journal : ITransactionJournal
        Transaction journal performing backup-protected atomic replacement.


    Returns
    -------
    written_path : str | None
        Updated `MEMORY.md` path, or `None` when `cwd` or `memories` is empty or no budget remains.


    Raises
    ------
    None.

    """

    if not cwd or not memories:
        return None
    memory_file = claude_home / "projects" / claude_project_slug(cwd) / "memory" / "MEMORY.md"
    existing = read_text_to_extend(memory_file)
    stripped = drop_memory_fences(existing).replace("\r\n", "\n").replace("\r", "\n").strip()
    to_sync = [
        mem
        for mem in memories
        if not paths_match(mem.source_path, str(memory_file))
        and (not stripped or mem.content.replace("\r\n", "\n").replace("\r", "\n").strip() not in stripped)
    ]
    if not to_sync:
        return None
    entries = "\n\n".join(f"### {mem.title}\n{mem.content}" for mem in to_sync)
    bounded = _compose_bounded_memory(stripped, entries, source_harness)
    if bounded is None:
        return None
    journal.replace_bytes_with_backup(str(memory_file), bounded.encode("utf-8"))
    return str(memory_file)
