import time
from pathlib import Path

from rehitch.adapters.filesystem import FileTransactionJournal
from rehitch.adapters.harnesses.codex.memory_io import read_codex_memories, sync_codex_memory_file
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import ProvenanceRef

_ADDED = MemorySnapshotEvent(
    scope="project",
    category="project",
    title="Tests",
    content="Run the tests first.",
    source_path="/work/api/MEMORY.md",
    turn_index=0,
    provenance=ProvenanceRef(
        source_harness="claude",
        source_session_id="session-1",
        record_index=0,
        native_record_type="memory_markdown",
    ),
)


def test_notes_are_read_without_the_section_that_rehitch_manages(tmp_path: Path) -> None:
    managed = '<!-- rehitch:begin source=claude cwd="/work/api" -->\nBrought along earlier\n<!-- rehitch:end -->\n'
    memory_file = tmp_path / "memories" / "MEMORY.md"
    memory_file.parent.mkdir()
    memory_file.write_text(f"Mine for /work/api\n\n{managed}", encoding="utf-8")
    memories = read_codex_memories(tmp_path, "/work/api", "session-1")
    assert [memory.content for memory in memories] == ["Mine for /work/api"]


def test_notes_full_of_begin_markers_alone_are_read_and_extended_without_a_long_search(tmp_path: Path) -> None:
    notes = "/work/api " + "<!--rehitch:begin-->" * 40_000
    memory_file = tmp_path / "memories" / "MEMORY.md"
    memory_file.parent.mkdir()
    memory_file.write_text(notes, encoding="utf-8")

    started = time.perf_counter()
    assert [memory.content for memory in read_codex_memories(tmp_path, "/work/api", "session-1")] == [notes]
    journal = FileTransactionJournal(tmp_path / "archives")
    sync_codex_memory_file(tmp_path, "/work/api", "claude", [_ADDED], journal)
    journal.commit()
    assert time.perf_counter() - started < 5
    extended = memory_file.read_text(encoding="utf-8")
    assert extended.startswith(notes)
    assert "Run the tests first." in extended
