import re
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.adapters.filesystem import FileTransactionJournal, claude_project_slug
from rehitch.adapters.harnesses.claude.memory_io import read_claude_memories, sync_claude_memory_file
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import ProvenanceRef

_NO_HEADER = re.compile(r"^---\s*\r?\n---\s*(?:\r?\n(?P<body>.*))?$", re.DOTALL)
_HEADER = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n(?P<body>.*))?$", re.DOTALL)
_ADDED = MemorySnapshotEvent(
    scope="project",
    category="project",
    title="Tests",
    content="Run the tests first.",
    source_path="/work/api/MEMORY.md",
    turn_index=0,
    provenance=ProvenanceRef(
        source_harness="codex",
        source_session_id="session-1",
        record_index=0,
        native_record_type="memory_markdown",
    ),
)
_MANAGED = "<!-- rehitch:begin source=codex -->\nBrought along earlier\n<!-- rehitch:end -->\n"
_PIECES = st.sampled_from(["---", "\n---", "\n", " ", "\n---\n", "-", "name: api", "note"])


def _contents(folder: Path, text: str) -> list[str]:
    (folder / "note.md").write_text(text, encoding="utf-8", newline="")
    return [memory.content for memory in read_claude_memories(folder, None, "session-1", memory_dir=folder)]


@settings(derandomize=True, database=None, max_examples=400)
@given(st.lists(_PIECES, max_size=10).map("".join))
def test_property_a_note_is_what_follows_its_front_matter(text: str) -> None:
    note = text.strip()
    found = _NO_HEADER.match(note) or _HEADER.match(note)
    body = (found["body"] or "").strip() if found else note
    with TemporaryDirectory() as folder:
        assert _contents(Path(folder), text) == ([body] if body else [])


def test_note_is_read_without_the_section_that_rehitch_manages(tmp_path: Path) -> None:
    assert _contents(tmp_path, f"Mine\n\n{_MANAGED}") == ["Mine"]


def test_sync_replaces_the_section_that_rehitch_manages_and_keeps_the_notes(tmp_path: Path) -> None:
    memory_file = tmp_path / "projects" / claude_project_slug("/work/api") / "memory" / "MEMORY.md"
    memory_file.parent.mkdir(parents=True)
    memory_file.write_text(f"Mine\n\n{_MANAGED}", encoding="utf-8")
    journal = FileTransactionJournal(tmp_path / "archives")
    sync_claude_memory_file(tmp_path, "/work/api", "codex", [_ADDED], journal)
    journal.commit()
    synced = memory_file.read_text(encoding="utf-8")
    assert synced.startswith("Mine\n")
    assert "Run the tests first." in synced
    assert "Brought along earlier" not in synced


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("---" + "\n" * 200_000 + "note", id="front-matter-never-closed"),
        pytest.param("<!--rehitch:begin-->" * 40_000, id="fences-never-ended"),
    ],
)
def test_note_full_of_openings_alone_is_read_without_a_long_search(tmp_path: Path, text: str) -> None:
    started = time.perf_counter()
    assert _contents(tmp_path, text) == [text]
    assert time.perf_counter() - started < 5
