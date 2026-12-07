import re
from collections.abc import Sequence
from pathlib import Path

from rehitch.adapters.filesystem import claude_project_slug, read_bounded_bytes
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.memories import MemoryCategory, MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId, ProvenanceRef

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)
_FENCED_BLOCK_RE = re.compile(
    r"<!--\s*rehitch:begin[^>]*-->.*?<!--\s*rehitch:end\s*-->\s*",
    re.DOTALL,
)
_VALID_CATEGORIES = frozenset({"user", "feedback", "project", "reference", "knowledge_item"})


def _parse_memory_file(path: Path, session_id: str) -> MemorySnapshotEvent | None:
    raw, _ = read_bounded_bytes(path, max_source_bytes=1_048_576)
    text = raw.decode("utf-8", errors="replace")
    cleaned = _FENCED_BLOCK_RE.sub("", text).strip()
    if not cleaned:
        return None

    category: MemoryCategory = "project"
    title = path.name
    body = cleaned
    fm_match = _FRONTMATTER_RE.match(cleaned)
    if fm_match is not None:
        header, body = fm_match.group(1), fm_match.group(2).strip()
        for line in header.splitlines():
            if line.startswith("type:"):
                raw_cat = line.split(":", 1)[1].strip()
                if raw_cat in _VALID_CATEGORIES:
                    category = raw_cat  # type: ignore[assignment]
            elif line.startswith("name:"):
                parsed_name = line.split(":", 1)[1].strip()
                if parsed_name:
                    title = parsed_name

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


    Returns
    -------
    memories : list[MemorySnapshotEvent]
        Discovered project and topic memory entries outside managed sync fences.


    Raises
    ------
    None.

    """

    if not cwd:
        return []
    mem_dir = claude_home / "projects" / claude_project_slug(cwd) / "memory"
    if not mem_dir.is_dir():
        return []
    items: list[MemorySnapshotEvent] = []
    for md_file in sorted(mem_dir.glob("*.md")):
        parsed = _parse_memory_file(md_file, session_id)
        if parsed is not None:
            items.append(parsed)
    return items


def _bound_memory_markdown(content: str, max_lines: int = 195, max_bytes: int = 24_000) -> str:
    lines = content.splitlines()
    if len(lines) > max_lines:
        lines = [*lines[: max_lines - 1], "... [truncated by rehitch to preserve Claude 200-line memory limit]"]
    bounded = "\n".join(lines)
    encoded = bounded.encode("utf-8")
    while len(encoded) > max_bytes:
        lines = lines[:-1]
        if not lines:
            return ""
        bounded = "\n".join(lines)
        encoded = bounded.encode("utf-8")
    return bounded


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
        Updated `MEMORY.md` path, or `None` when `cwd` or `memories` is empty.


    Raises
    ------
    None.

    """

    if not cwd or not memories:
        return None
    memory_file = claude_home / "projects" / claude_project_slug(cwd) / "memory" / "MEMORY.md"
    existing = memory_file.read_text(encoding="utf-8", errors="replace") if memory_file.exists() else ""
    stripped = _FENCED_BLOCK_RE.sub("", existing).strip()
    entries = "\n\n".join(f"### {mem.title}\n{mem.content}" for mem in memories)
    fenced = f"<!-- rehitch:begin source={source_harness} -->\n{entries}\n<!-- rehitch:end -->"
    combined = f"{stripped}\n\n{fenced}\n" if stripped else f"{fenced}\n"
    bounded = _bound_memory_markdown(combined) + "\n"
    journal.replace_bytes_with_backup(str(memory_file), bounded.encode("utf-8"))
    return str(memory_file)
