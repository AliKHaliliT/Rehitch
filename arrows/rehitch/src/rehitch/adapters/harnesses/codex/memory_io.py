import re
from collections.abc import Sequence
from pathlib import Path

from rehitch.adapters.filesystem import read_bounded_bytes
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId, ProvenanceRef

_FENCED_BLOCK_RE = re.compile(
    r"<!--\s*rehitch:begin[^>]*-->.*?<!--\s*rehitch:end\s*-->\s*",
    re.DOTALL,
)


def read_codex_memories(
    codex_home: Path,
    cwd: str | None,
    session_id: str,
) -> list[MemorySnapshotEvent]:

    """

    Read relevant project notes from `<codex_home>/memories/MEMORY.md` matching `cwd`.


    Parameters
    ----------
    codex_home : Path
        Root Codex configuration directory (`~/.codex`).
    cwd : str | None
        Workspace working directory used to select matching memory sections.
    session_id : str
        Parent Codex session identifier recorded in provenance.


    Returns
    -------
    memories : list[MemorySnapshotEvent]
        Relevant workspace memory snapshots extracted outside managed rehitch fences.


    Raises
    ------
    None.

    """

    if not cwd:
        return []
    memory_file = codex_home / "memories" / "MEMORY.md"
    if not memory_file.is_file():
        return []
    raw, _ = read_bounded_bytes(memory_file, max_source_bytes=1_048_576)
    text = _FENCED_BLOCK_RE.sub("", raw.decode("utf-8", errors="replace")).strip()
    if not text:
        return []
    repo_name = Path(cwd).name
    if cwd not in text and repo_name not in text:
        return []
    return [
        MemorySnapshotEvent(
            scope="project",
            category="project",
            title="MEMORY.md",
            content=text,
            source_path=str(memory_file),
            turn_index=0,
            provenance=ProvenanceRef(
                source_harness="codex",
                source_session_id=session_id,
                record_index=0,
                native_record_type="memory_markdown",
            ),
        )
    ]


def sync_codex_memory_file(
    codex_home: Path,
    cwd: str | None,
    source_harness: HarnessId,
    memories: Sequence[MemorySnapshotEvent],
    journal: ITransactionJournal,
) -> str | None:

    """

    Write carried memories inside a workspace-scoped fence in `<codex_home>/memories/MEMORY.md`.


    Parameters
    ----------
    codex_home : Path
        Destination Codex configuration root (`~/.codex`).
    cwd : str | None
        Target workspace working directory labeling the synced section.
    source_harness : HarnessId
        Source harness identifier written on the managed fence header.
    memories : Sequence[MemorySnapshotEvent]
        Carried memory snapshots to serialize.
    journal : ITransactionJournal
        Transaction journal performing backup-protected atomic writes.


    Returns
    -------
    written_path : str | None
        Updated `MEMORY.md` path, or `None` when no workspace or memories are present.


    Raises
    ------
    None.

    """

    if not cwd or not memories:
        return None
    memory_file = codex_home / "memories" / "MEMORY.md"
    existing = memory_file.read_text(encoding="utf-8", errors="replace") if memory_file.exists() else ""
    stripped = _FENCED_BLOCK_RE.sub("", existing).strip()
    entries = "\n\n".join(f"### {mem.title} ({cwd})\n{mem.content}" for mem in memories)
    fenced = f"<!-- rehitch:begin source={source_harness} cwd={cwd} -->\n{entries}\n<!-- rehitch:end -->"
    combined = f"{stripped}\n\n{fenced}\n" if stripped else f"{fenced}\n"
    journal.replace_bytes_with_backup(str(memory_file), combined.encode("utf-8"))
    return str(memory_file)
