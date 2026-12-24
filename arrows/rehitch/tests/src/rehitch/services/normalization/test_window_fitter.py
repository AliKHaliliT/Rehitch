import time
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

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
from rehitch.services.normalization import fit_to_target_window, render_full_archive_markdown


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


def _multi_compacted_session() -> CanonicalSession:
    big = "history " * 400
    events: list[TimelineEvent] = [
        MemorySnapshotEvent(
            scope="project",
            category="project",
            title="MEMORY.md",
            content="- Keep auth checks strict",
            source_path="/repo/MEMORY.md",
            provenance=_ref(0),
        ),
        UserMessageEvent(text="Turn 0 goal", turn_index=0, provenance=_ref(1)),
        AssistantMessageEvent(text="Turn 0 plan", turn_index=0, provenance=_ref(2)),
        UserMessageEvent(text=big, turn_index=1, provenance=_ref(3)),
        AssistantMessageEvent(text=big, turn_index=1, provenance=_ref(4)),
        CompactionEvent(summary_text="LLM summary #1: setup", auto=True, turn_index=1, provenance=_ref(5)),
        UserMessageEvent(text=big, turn_index=2, provenance=_ref(6)),
        AssistantMessageEvent(text=big, turn_index=2, provenance=_ref(7)),
        CompactionEvent(
            summary_text="LLM summary #2: refactored auth module",
            auto=True,
            turn_index=2,
            provenance=_ref(8),
        ),
        UserMessageEvent(text="Check final edge case", turn_index=3, provenance=_ref(9)),
        AssistantMessageEvent(text="Edge case handled cleanly.", turn_index=3, provenance=_ref(10)),
    ]
    return CanonicalSession(
        session_id="multi-compact",
        source_harness="claude",
        source_path="/workspace/multi-compact.jsonl",
        source_sha256="e" * 64,
        events=tuple(events),
        raw_record_count=len(events),
    )


def test_native_compaction_replay_passes_through_without_archive(tmp_path: Path) -> None:
    journal = FileTransactionJournal(tmp_path / "archives")
    session = _multi_compacted_session()

    fitted, archive_path, est = fit_to_target_window(
        session,
        max_tokens=500,
        journal=journal,
        native_compaction_replay=True,
    )
    journal.commit()

    assert archive_path is None
    assert fitted == session
    assert sum(1 for ev in fitted.events if isinstance(ev, CompactionEvent)) == 2
    assert est <= 500


def test_active_compaction_fit_preserves_latest_llm_summary_for_non_replay_targets(
    tmp_path: Path,
) -> None:
    journal = FileTransactionJournal(tmp_path / "archives")
    session = _multi_compacted_session()

    fitted, archive_path, est = fit_to_target_window(
        session,
        max_tokens=600,
        journal=journal,
        native_compaction_replay=False,
    )
    journal.commit()

    assert archive_path is not None
    assert est <= 600
    assert Path(archive_path).exists()
    compactions = [ev for ev in fitted.events if isinstance(ev, CompactionEvent)]
    assert len(compactions) == 1
    assert "LLM summary #2: refactored auth module" in compactions[0].summary_text
    assert compactions[0].archive_path == archive_path
    assert any(isinstance(ev, UserMessageEvent) and ev.text == "Turn 0 goal" for ev in fitted.events)
    assert any(isinstance(ev, AssistantMessageEvent) and ev.text == "Edge case handled cleanly." for ev in fitted.events)


def test_tier3_eviction_retains_prior_native_compaction_summary(tmp_path: Path) -> None:
    journal = FileTransactionJournal(tmp_path / "archives")
    big = "payload " * 600
    events: list[TimelineEvent] = [
        UserMessageEvent(text="Turn 0 start", turn_index=0, provenance=_ref(0)),
        AssistantMessageEvent(text="Turn 0 ok", turn_index=0, provenance=_ref(1)),
        UserMessageEvent(text=big, turn_index=1, provenance=_ref(2)),
        CompactionEvent(
            summary_text="Prior rich LLM summary covering database migration.",
            auto=True,
            turn_index=1,
            provenance=_ref(3),
        ),
        UserMessageEvent(text=big, turn_index=2, provenance=_ref(4)),
        AssistantMessageEvent(text="Heavy post-compaction turn 2", turn_index=2, provenance=_ref(5)),
        UserMessageEvent(text="Final turn 3", turn_index=3, provenance=_ref(6)),
        AssistantMessageEvent(text="Final reply 3", turn_index=3, provenance=_ref(7)),
    ]
    session = CanonicalSession(
        session_id="tier3-prior",
        source_harness="claude",
        source_path="/workspace/tier3.jsonl",
        source_sha256="f" * 64,
        events=tuple(events),
        raw_record_count=len(events),
    )

    fitted, archive_path, _ = fit_to_target_window(session, max_tokens=500, journal=journal)
    journal.commit()

    assert archive_path is not None
    compactions = [ev for ev in fitted.events if isinstance(ev, CompactionEvent)]
    assert len(compactions) == 1
    assert "Prior compaction summary:" in compactions[0].summary_text
    assert "Prior rich LLM summary covering database migration." in compactions[0].summary_text


def test_giant_single_turn_tool_output_is_archived_and_bounded(tmp_path: Path) -> None:
    journal = FileTransactionJournal(tmp_path / "archives")
    giant_log = "HEADER_START\n" + ("log line 1234567890\n" * 1_000) + "FOOTER_END"
    session = CanonicalSession(
        session_id="giant-turn",
        source_harness="claude",
        source_path="/workspace/giant.jsonl",
        source_sha256="0" * 64,
        events=(
            UserMessageEvent(text="Run full build", turn_index=0, provenance=_ref(0)),
            ToolExchangeEvent(
                call_id="call_giant",
                tool_name="Bash",
                source_harness="claude",
                arguments_json='{"command":"make all"}',
                output_text=giant_log,
                turn_index=0,
                provenance=_ref(1),
            ),
            AssistantMessageEvent(text="Build finished.", turn_index=0, provenance=_ref(2)),
        ),
        raw_record_count=3,
    )

    fitted, archive_path, est = fit_to_target_window(session, max_tokens=1_000, journal=journal)
    journal.commit()

    assert archive_path is not None
    assert est <= 1_000
    assert giant_log in Path(archive_path).read_text(encoding="utf-8")
    tool_ev = next(ev for ev in fitted.events if isinstance(ev, ToolExchangeEvent))
    assert "HEADER_START" in tool_ev.output_text
    assert "FOOTER_END" in tool_ev.output_text
    assert archive_path in tool_ev.output_text
    assert len(tool_ev.output_text) < len(giant_log)

    # Multi-turn session whose final turn carries an oversized tool dump must also stay <= max_tokens.
    multi = CanonicalSession(
        session_id="giant-last-turn",
        source_harness="claude",
        source_path="/workspace/giant-last.jsonl",
        source_sha256="1" * 64,
        events=(
            UserMessageEvent(text="Turn 0 prompt", turn_index=0, provenance=_ref(0)),
            AssistantMessageEvent(text="Turn 0 reply", turn_index=0, provenance=_ref(1)),
            UserMessageEvent(text="Turn 1 run big build", turn_index=1, provenance=_ref(2)),
            ToolExchangeEvent(
                call_id="call_giant_t1",
                tool_name="Bash",
                source_harness="claude",
                arguments_json='{"command":"pytest -vv"}',
                output_text=giant_log,
                turn_index=1,
                provenance=_ref(3),
            ),
            AssistantMessageEvent(text="Turn 1 done.", turn_index=1, provenance=_ref(4)),
        ),
        raw_record_count=5,
    )
    fitted_m, archive_m, est_m = fit_to_target_window(multi, max_tokens=1_000, journal=journal)
    journal.commit()
    assert archive_m is not None
    assert est_m <= 1_000
    t1_tool = next(ev for ev in fitted_m.events if isinstance(ev, ToolExchangeEvent))
    assert archive_m in t1_tool.output_text
    assert len(t1_tool.output_text) < len(giant_log)


def test_giant_english_prose_tool_output_shrinks_within_budget(tmp_path: Path) -> None:
    journal = FileTransactionJournal(tmp_path / "archives")
    prose_paragraph = (
        "Documentation explains how offline transfers preserve chronological provenance across "
        "every supported local coding harness without calling external network services.\n"
    )
    giant_prose = "PROSE_HEAD\n" + (prose_paragraph * 500) + "PROSE_TAIL"
    session = CanonicalSession(
        session_id="giant-prose",
        source_harness="claude",
        source_path="/workspace/giant-prose.jsonl",
        source_sha256="2" * 64,
        events=(
            UserMessageEvent(text="Read documentation", turn_index=0, provenance=_ref(0)),
            ToolExchangeEvent(
                call_id="call_prose",
                tool_name="Read",
                source_harness="claude",
                arguments_json='{"file_path":"docs/GUIDE.md"}',
                output_text=giant_prose,
                turn_index=0,
                provenance=_ref(1),
            ),
            AssistantMessageEvent(text="Summarized the guide.", turn_index=0, provenance=_ref(2)),
        ),
        raw_record_count=3,
    )

    fitted, archive_path, est = fit_to_target_window(session, max_tokens=1_000, journal=journal)
    journal.commit()

    assert archive_path is not None
    assert est <= 1_000
    tool_ev = next(ev for ev in fitted.events if isinstance(ev, ToolExchangeEvent))
    assert "PROSE_HEAD" in tool_ev.output_text
    assert "PROSE_TAIL" in tool_ev.output_text
    assert archive_path in tool_ev.output_text


class _UndecodableArchiveJournal(FileTransactionJournal):
    def write_archive(self, archive_name: str, content: str) -> str:
        content.encode("utf-8")
        return f"/archives-\udce9/{archive_name}"


@pytest.mark.parametrize(
    ("max_tokens", "biggest_output"),
    [
        pytest.param(600, "", id="kept-native-summary"),
        pytest.param(300, "", id="evicted-turns"),
        pytest.param(900, "word " * 4_000, id="truncated-output"),
    ],
)
def test_archive_under_an_undecodable_name_leaves_every_event_encodable(
    tmp_path: Path,
    max_tokens: int,
    biggest_output: str,
) -> None:
    session = _multi_compacted_session().model_copy(update={"source_path": "/store-\udce9/s.jsonl"})
    if biggest_output:
        tool = ToolExchangeEvent(
            call_id="c1",
            tool_name="Bash",
            source_harness="claude",
            arguments_json="{}",
            output_text=biggest_output,
            turn_index=3,
            provenance=_ref(11),
        )
        session = session.model_copy(update={"events": (*session.events, tool)})

    fitted, archive_path, _ = fit_to_target_window(
        session, max_tokens=max_tokens, journal=_UndecodableArchiveJournal(tmp_path / "archives")
    )

    assert archive_path == "/archives-\udce9/multi-compact-overflow.md"
    assert "/archives-\ufffd/multi-compact-overflow.md" in "".join(ev.model_dump_json() for ev in fitted.events)


def _archive_of_output(output_text: str) -> str:
    exchange = ToolExchangeEvent(
        call_id="call_1",
        tool_name="Read",
        source_harness="claude",
        arguments_json="{}",
        output_text=output_text,
        turn_index=0,
        provenance=_ref(0),
    )
    return render_full_archive_markdown(
        CanonicalSession(
            session_id="fences",
            source_harness="claude",
            source_path="/workspace/fences.jsonl",
            source_sha256="3" * 64,
            events=(exchange,),
            raw_record_count=1,
        )
    )


@settings(derandomize=True, database=None, max_examples=200)
@given(st.text(alphabet="`a\n", max_size=16))
def test_property_an_archived_output_stands_in_the_shortest_fence_it_does_not_hold(output_text: str) -> None:
    fence = "```"
    while fence in output_text:
        fence += "`"
    assert f"\n\n{fence}\n{output_text}\n{fence}\n" in _archive_of_output(output_text)


def test_output_with_a_long_run_of_backticks_is_archived_without_a_long_search() -> None:
    output_text = "a" * 400_000 + "`" * 160_000
    started = time.perf_counter()
    archive = _archive_of_output(output_text)
    assert time.perf_counter() - started < 5
    assert f"\n{'`' * 160_001}\n{output_text}\n" in archive
