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


def test_window_fitter_image_tokens_turn0_pinning_and_chronology(tmp_path: Path) -> None:
    from rehitch.domain.schemas.events import MediaAttachment
    from rehitch.services.normalization import estimate_event_tokens

    # H2: 1 MB base64 image must NOT inflate tokens by ~333k; it counts ~512 + tiny JSON overhead.
    huge_b64 = "A" * 1_000_000
    img_user = UserMessageEvent(
        text="Inspect screenshot",
        attachments=(MediaAttachment(mime_type="image/png", base64_data=huge_b64),),
        turn_index=0,
        provenance=_ref(0),
    )
    est = estimate_event_tokens(img_user)
    assert est < 1_000

    journal = FileTransactionJournal(tmp_path / "archives")
    img_session = CanonicalSession(
        session_id="img-session",
        source_harness="claude",
        source_path="/workspace/img.jsonl",
        source_sha256="c" * 64,
        events=(
            img_user,
            AssistantMessageEvent(text="Looks good.", turn_index=0, provenance=_ref(1)),
        ),
        raw_record_count=2,
    )
    fitted_img, archive_img, _ = fit_to_target_window(img_session, max_tokens=5_000, journal=journal)
    assert archive_img is None
    assert fitted_img == img_session

    # H2: Turn 0 with no Turn 0 assistant reply does NOT steal Turn 1 assistant; late artifact stays after CompactionEvent.
    big = "detail " * 350
    events: list[TimelineEvent] = [
        UserMessageEvent(text="Turn 0 only prompt", turn_index=0, provenance=_ref(0)),
        UserMessageEvent(text=big, turn_index=1, provenance=_ref(1)),
        AssistantMessageEvent(text="Turn 1 reply must stay evicted", turn_index=1, provenance=_ref(2)),
        UserMessageEvent(text=big, turn_index=2, provenance=_ref(3)),
        AssistantMessageEvent(text="Turn 2 reply", turn_index=2, provenance=_ref(4)),
        UserMessageEvent(text="Turn 3 prompt", turn_index=3, provenance=_ref(5)),
        ArtifactSnapshotEvent(
            artifact_kind="plan",
            title="late_plan.md",
            source_relpath="plans/late_plan.md",
            content="# Late Turn 3 Plan",
            turn_index=3,
            provenance=_ref(6),
        ),
        AssistantMessageEvent(text="Turn 3 reply", turn_index=3, provenance=_ref(7)),
    ]
    chrono_session = CanonicalSession(
        session_id="chrono-test",
        source_harness="claude",
        source_path="/workspace/chrono.jsonl",
        source_sha256="d" * 64,
        events=tuple(events),
        raw_record_count=len(events),
    )
    fitted_c, arch_c, _ = fit_to_target_window(chrono_session, max_tokens=300, journal=journal)
    journal.commit()
    assert arch_c is not None
    comp_idx = next(i for i, ev in enumerate(fitted_c.events) if isinstance(ev, CompactionEvent))
    art_idx = next(i for i, ev in enumerate(fitted_c.events) if isinstance(ev, ArtifactSnapshotEvent))
    assert art_idx > comp_idx
    assert not any(
        isinstance(ev, AssistantMessageEvent) and "Turn 1 reply must stay evicted" in ev.text
        for ev in fitted_c.events[:comp_idx]
    )
