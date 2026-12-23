import re
from collections.abc import Sequence
from pathlib import Path

from rehitch.adapters.filesystem import (
    path_verdict,
    paths_match,
    read_bounded_bytes,
    read_text_to_extend,
)
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId, ProvenanceRef
from rehitch.domain.schemas.text import replace_lone_surrogates

_FENCED_BLOCK_RE = re.compile(
    r"<!--\s*rehitch:begin(?P<attrs>[^>]*)-->.*?<!--\s*rehitch:end\s*-->\s*",
    re.DOTALL,
)
_QUOTED_CWD_RE = re.compile(r'\bcwd="([^"]+)"')
_UNQUOTED_CWD_RE = re.compile(r"\bcwd=([^\s>]+)")
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+)$")
_NO_HEADING = 7


def _extract_fence_cwd(attrs: str) -> str | None:
    q_match = _QUOTED_CWD_RE.search(attrs)
    if q_match is not None:
        return q_match.group(1).strip()
    u_match = _UNQUOTED_CWD_RE.search(attrs)
    if u_match is not None:
        return u_match.group(1).strip()
    return None


def _split_markdown_sections(text: str) -> list[tuple[int, str, str]]:
    sections: list[tuple[int, str, list[str]]] = [(_NO_HEADING, "MEMORY.md", [])]
    in_code = False
    for line in text.splitlines():
        in_code ^= line.lstrip().startswith("```")
        heading = None if in_code else _HEADING_RE.match(line)
        if heading is not None:
            sections.append((len(heading.group(1)), heading.group(2).strip(), []))
        sections[-1][2].append(line)
    return [(level, title, body) for level, title, lines in sections if (body := "\n".join(lines).strip())]


def _sections_of_workspace(text: str, cwd: str) -> list[tuple[str, str]]:
    matched: list[tuple[str, str]] = []
    enclosing: list[tuple[int, bool | None]] = []
    for level, title, body in _split_markdown_sections(text):
        while enclosing and enclosing[-1][0] >= level:
            enclosing.pop()
        verdict = path_verdict(body, cwd)
        if verdict is None and enclosing and enclosing[-1][1] is False:
            # A section without a path is about the project that the heading above it names.
            verdict = False
        if verdict or (verdict is None and _names_folder(body, cwd)):
            matched.append((title, body))
        enclosing.append((level, verdict))
    return matched


def _names_folder(section_text: str, cwd: str) -> bool:
    repo_name = Path(cwd.rstrip("/\\")).name
    if len(repo_name) < 2:
        return False
    pattern = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(repo_name)}(?![A-Za-z0-9_-])", re.IGNORECASE)
    return pattern.search(section_text) is not None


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
    try:
        raw, _ = read_bounded_bytes(memory_file, max_source_bytes=1_048_576)
    except CorruptSessionError:
        return []
    decoded = raw.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    text = _FENCED_BLOCK_RE.sub("", decoded).strip()
    if not text:
        return []
    return [
        MemorySnapshotEvent(
            scope="project",
            category="project",
            title=title,
            content=body,
            source_path=str(memory_file),
            turn_index=0,
            provenance=ProvenanceRef(
                source_harness="codex",
                source_session_id=session_id,
                record_index=0,
                native_record_type="memory_markdown",
            ),
        )
        for title, body in _sections_of_workspace(text, cwd)
    ]


def _strip_matching_cwd_fences(existing: str, cwd: str) -> str:
    def _replace(match: re.Match[str]) -> str:
        fence_cwd = _extract_fence_cwd(match.group("attrs"))
        if fence_cwd is not None and paths_match(fence_cwd, cwd):
            return ""
        return match.group(0)

    return _FENCED_BLOCK_RE.sub(_replace, existing).strip()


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
    existing = read_text_to_extend(memory_file)
    preserved = _strip_matching_cwd_fences(existing, cwd).replace("\r\n", "\n").replace("\r", "\n")
    to_sync = [
        mem
        for mem in memories
        if not paths_match(mem.source_path, str(memory_file))
        and (not preserved or mem.content.replace("\r\n", "\n").replace("\r", "\n").strip() not in preserved)
    ]
    if not to_sync:
        return None
    safe_cwd = replace_lone_surrogates(cwd).replace('"', "").replace("\n", " ").replace("\r", "")
    entries = "\n\n".join(f"### {mem.title} ({safe_cwd})\n{mem.content}" for mem in to_sync)
    fenced = f'<!-- rehitch:begin source={source_harness} cwd="{safe_cwd}" -->\n{entries}\n<!-- rehitch:end -->'
    combined = f"{preserved}\n\n{fenced}\n" if preserved else f"{fenced}\n"
    journal.replace_bytes_with_backup(str(memory_file), combined.encode("utf-8"))
    return str(memory_file)
