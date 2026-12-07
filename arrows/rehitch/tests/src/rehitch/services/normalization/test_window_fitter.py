from pathlib import Path

from rehitch.adapters.filesystem import FileTransactionJournal
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.normalization import fit_to_target_window


def _ref(idx: int) -> ProvenanceRef:
    return ProvenanceRef(source_harness="antigravity", source_session_id="ag-1", record_index=idx)


def test_small_session_fits_without_archive(tmp_path: Path) -> None:
    journal = FileTransactionJournal(tmp_path / "archives")
    session = CanonicalSession(
        session_id="ag-1",
        source_harness="antigravity",
        source_path="/workspace/ag-1.db",
        source_sha256="a" * 64,
        events=(
            UserMessageEvent(text="Hi", turn_index=0, provenance=_ref(0)),
            AssistantMessageEvent(text="Hello", turn_index=0, provenance=_ref(1)),
        ),
        raw_record_count=2,
    )
    fitted, archive_path, est = fit_to_target_window(session, max_tokens=10_000, journal=journal)
    assert fitted == session
    assert archive_path is None
    assert est > 0
    journal.commit()


def test_overflow_archives_full_timeline_and_pins_essentials(tmp_path: Path) -> None:
    journal = FileTransactionJournal(tmp_path / "archives")
    big_text = "word " * 400
    events: list[TimelineEvent] = [
        MemorySnapshotEvent(
            scope="project",
            category="project",
            title="MEMORY.md",
            content="- Important rule",
            source_path="/repo/MEMORY.md",
            provenance=_ref(0),
        ),
        UserMessageEvent(text="Turn 0 prompt", turn_index=0, provenance=_ref(1)),
        AssistantMessageEvent(text="Turn 0 reply", turn_index=0, provenance=_ref(2)),
        UserMessageEvent(text=big_text, turn_index=1, provenance=_ref(3)),
        StateSwitchEvent(
            switch_type="model",
            previous_value="model-1",
            new_value="model-2",
            turn_index=1,
            provenance=_ref(4),
        ),
        ToolExchangeEvent(
            call_id="call_1",
            tool_name="Edit",
            source_harness="claude",
            arguments_json='{"file_path":"src/main.py"}',
            output_text=big_text,
            turn_index=1,
            provenance=_ref(5),
        ),
        SubagentRunEvent(
            subagent_id="sub_1",
            role_or_name="Auditor",
            prompt="Check src",
            status="completed",
            final_output=big_text,
            turn_index=1,
            provenance=_ref(6),
        ),
        AssistantMessageEvent(text="Turn 1 done", turn_index=1, provenance=_ref(7)),
        ArtifactSnapshotEvent(
            artifact_kind="plan",
            title="plan.md",
            source_relpath="brain/plan.md",
            content="# Older plan",
            turn_index=1,
            provenance=_ref(8),
        ),
        ArtifactSnapshotEvent(
            artifact_kind="plan",
            title="plan.md",
            source_relpath="brain/plan.md",
            content="# Latest plan",
            turn_index=2,
            provenance=_ref(9),
        ),
        UserMessageEvent(text="Latest turn prompt", turn_index=2, provenance=_ref(10)),
        AssistantMessageEvent(text="Latest turn reply", turn_index=2, provenance=_ref(11)),
    ]
    session = CanonicalSession(
        session_id="ag-overflow",
        source_harness="antigravity",
        source_path="/workspace/ag-overflow.db",
        source_sha256="b" * 64,
        events=tuple(events),
        raw_record_count=len(events),
    )

    fitted, archive_path, _ = fit_to_target_window(session, max_tokens=500, journal=journal)
    journal.commit()

    assert archive_path is not None
    archive_content = Path(archive_path).read_text(encoding="utf-8")
    assert "Turn 0 prompt" in archive_content
    assert "Turn 1 done" in archive_content
    assert "Latest turn reply" in archive_content

    assert any(isinstance(ev, MemorySnapshotEvent) for ev in fitted.events)
    assert any(isinstance(ev, StateSwitchEvent) and ev.new_value == "model-2" for ev in fitted.events)
    compactions = [ev for ev in fitted.events if isinstance(ev, CompactionEvent)]
    assert len(compactions) == 1
    assert "src/main.py" in compactions[0].summary_text
    assert "Auditor (completed)" in compactions[0].summary_text
    assert archive_path in compactions[0].summary_text
    artifacts = [ev for ev in fitted.events if isinstance(ev, ArtifactSnapshotEvent)]
    assert len(artifacts) == 1
    assert artifacts[0].content == "# Latest plan"
