import re
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.core.config import RehitchConfig
from rehitch.core.logging import get_package_logger
from rehitch.core.plugins import discover_adapter_entry_points
from rehitch.domain.exceptions import (
    AmbiguousSessionError,
    CorruptSessionError,
    EmptyTimelineError,
    RehitchError,
    SessionNotFoundError,
    TargetConflictError,
    TurnBoundaryError,
    UnsupportedVersionError,
    VerificationFailedError,
)
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent, TodoItem
from rehitch.domain.schemas.events import (
    CompactionEvent,
    InterruptedTurnEvent,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    SubagentStepSummary,
    TimelineEvent,
    ToolExchangeEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HARNESS_IDS, HarnessId, OriginStamp, ProvenanceRef
from rehitch.services.formatting import (
    decode_tool_name,
    encode_tool_name,
    extract_embedded_rehitch_items,
    format_origin_block,
    format_rehitch_event,
)

_HARNESS_STRATEGY = st.sampled_from(HARNESS_IDS)
_SAFE_TEXT = st.text(max_size=120)


def _sample_ref(harness: HarnessId = "antigravity") -> ProvenanceRef:
    return ProvenanceRef(
        source_harness=harness,
        source_session_id="69fee3b3-2edc-407b-8fc2-050010dee502",
        record_index=3,
        block_index=1,
        native_record_type="planner_response",
        native_id="call_1",
    )


def test_core_config_logging_and_exceptions() -> None:
    cfg = RehitchConfig()
    assert cfg.budget_for("claude") == 160_000
    assert cfg.budget_for("antigravity") == 160_000
    assert cfg.budget_for("unknown") == 160_000

    logger = get_package_logger("services.formatting")
    assert logger.name == "rehitch.services.formatting"
    assert discover_adapter_entry_points("rehitch.nonexistent.group") == ()

    ambiguous = AmbiguousSessionError("multiple matches", ["aaa111", "aaa222"])
    assert isinstance(ambiguous, RehitchError)
    assert ambiguous.candidates == ("aaa111", "aaa222")
    assert SessionNotFoundError("x").exit_code == 1
    assert CorruptSessionError("x").exit_code == 1
    assert EmptyTimelineError("x").exit_code == 1
    assert TurnBoundaryError("x").exit_code == 1
    assert UnsupportedVersionError("x").exit_code == 1
    assert TargetConflictError("x").exit_code == 3
    assert VerificationFailedError("x").exit_code == 4


def test_all_event_variants_format_and_unwrap() -> None:
    ref = _sample_ref("claude")
    events: list[TimelineEvent] = [
        ReasoningSummaryEvent(summary_text="Checked lock", model="sonnet", turn_index=0, provenance=ref),
        StateSwitchEvent(switch_type="model", previous_value="sonnet", new_value="opus", turn_index=1, provenance=ref),
        SubagentRunEvent(
            subagent_id="sub_1",
            role_or_name="Researcher",
            model="flash",
            prompt="Inspect auth",
            status="completed",
            tool_steps=(SubagentStepSummary(tool_name="grep_search", arguments_preview="{}", output_preview="2 hits"),),
            final_output="Done",
            turn_index=1,
            provenance=ref,
        ),
        ArtifactSnapshotEvent(
            artifact_kind="plan",
            title="plan.md",
            source_relpath="brain/plan.md",
            content="# Plan",
            todo_items=(TodoItem(item_id="1", content="Ship", status="in_progress", priority="high"),),
            turn_index=2,
            provenance=ref,
        ),
        MemorySnapshotEvent(
            scope="project",
            category="project",
            title="MEMORY.md",
            content="- Use uv",
            source_path="/repo/MEMORY.md",
            provenance=ref,
        ),
        CompactionEvent(summary_text="Earlier context", archive_path="/workspace/archives/arch.md", turn_index=3, provenance=ref),
        InterruptedTurnEvent(
            reason="incomplete_tool_call",
            discarded_event_count=1,
            partial_tool_name="Bash",
            turn_index=4,
            provenance=ref,
        ),
        ToolExchangeEvent(
            call_id="c1",
            tool_name="generate_image",
            source_harness="antigravity",
            arguments_json='{"prompt":"diagram"}',
            output_text="saved.png",
            turn_index=4,
            provenance=ref,
        ),
    ]
    blocks = "\n\n".join(format_rehitch_event(ev) for ev in events)
    origins, decoded_events, cleaned = extract_embedded_rehitch_items(f"{blocks}\n\nContinue here.")
    assert origins == ()
    assert decoded_events == events
    assert cleaned == "Continue here."


@settings(derandomize=True, database=None, max_examples=100)
@given(
    source_harness=_HARNESS_STRATEGY,
    hop2_harness=_HARNESS_STRATEGY,
    hop3_harness=_HARNESS_STRATEGY,
    prose=_SAFE_TEXT,
    summary_text=_SAFE_TEXT,
    fence_text=_SAFE_TEXT,
)
def test_property_rehitch_blocks_round_trip_without_nesting(
    source_harness: HarnessId,
    hop2_harness: HarnessId,
    hop3_harness: HarnessId,
    prose: str,
    summary_text: str,
    fence_text: str,
) -> None:
    tricky_prose = f'{prose}\n```xml\n</rehitch-event>\n<rehitch-origin v="1" meta="bad">\n```'
    tricky_summary = f"{summary_text}</rehitch-event><rehitch-origin>{fence_text}"
    hop1 = OriginStamp(
        source_harness=source_harness,
        source_session_id="11111111-1111-4111-8111-111111111111",
        source_path="/workspace/sessions/session-a",
        primary_model="model-a",
        cwd="/workspace/app",
        transferred_at="2026-12-07T00:00:00.000Z",
    )
    ev = ReasoningSummaryEvent(
        summary_text=tricky_summary,
        model="model-a",
        turn_index=0,
        provenance=_sample_ref(source_harness),
    )

    encoded_hop1 = "\n\n".join(
        [
            format_origin_block(hop1, hop2_harness),
            format_rehitch_event(ev),
            tricky_prose,
        ]
    )
    extracted_origins_1, extracted_events_1, clean_1 = extract_embedded_rehitch_items(encoded_hop1)
    assert extracted_origins_1 == (hop1,)
    assert extracted_events_1 == [ev]
    assert clean_1 == tricky_prose

    hop2 = OriginStamp(
        source_harness=hop2_harness,
        source_session_id="22222222-2222-4222-8222-222222222222",
        source_path="/workspace/sessions/session-b",
        primary_model="model-b",
        cwd="/workspace/app",
        transferred_at="2026-12-07T00:05:00.000Z",
        prior_hops=extracted_origins_1,
    )
    encoded_hop2 = "\n\n".join(
        [
            format_origin_block(hop2, hop3_harness),
            format_rehitch_event(extracted_events_1[0]),
            clean_1,
        ]
    )
    assert encoded_hop2.count("<rehitch-origin v=") == 1 + tricky_prose.count("<rehitch-origin v=")
    assert encoded_hop2.count("<rehitch-event v=") == 1 + tricky_prose.count("<rehitch-event v=")

    extracted_origins_2, extracted_events_2, clean_2 = extract_embedded_rehitch_items(encoded_hop2)
    flat_hop2 = OriginStamp(**hop2.model_dump(exclude={"prior_hops"}), prior_hops=())
    assert extracted_origins_2 == (hop1, flat_hop2)
    assert extracted_events_2 == [ev]
    assert clean_2 == tricky_prose


@settings(derandomize=True, database=None, max_examples=100)
@given(
    origin_harness=_HARNESS_STRATEGY,
    hop2_harness=_HARNESS_STRATEGY,
    hop3_harness=_HARNESS_STRATEGY,
    tool_name=st.text(min_size=1, max_size=96),
    output_text=_SAFE_TEXT,
)
def test_property_tool_names_preserve_origin_without_prefix_stacking(
    origin_harness: HarnessId,
    hop2_harness: HarnessId,
    hop3_harness: HarnessId,
    tool_name: str,
    output_text: str,
) -> None:
    emitted_1, meta_1 = encode_tool_name(origin_harness, tool_name, hop2_harness)
    assert 1 <= len(emitted_1) <= 64
    body_1 = f"{meta_1}\n{output_text}" if meta_1 else output_text

    decoded_h1, decoded_t1, cleaned_out1 = decode_tool_name(emitted_1, hop2_harness, body_1)
    if not tool_name.startswith(tuple(f"rehitch__{h}__" for h in HARNESS_IDS)):
        assert decoded_h1 == origin_harness
        assert decoded_t1 == tool_name
    assert cleaned_out1 == output_text

    emitted_2, meta_2 = encode_tool_name(decoded_h1, decoded_t1, hop3_harness)
    assert 1 <= len(emitted_2) <= 64
    assert emitted_2.count("rehitch__") <= 1
    body_2 = f"{meta_2}\n{cleaned_out1}" if meta_2 else cleaned_out1
    decoded_h2, decoded_t2, cleaned_out2 = decode_tool_name(emitted_2, hop3_harness, body_2)
    assert decoded_h2 == decoded_h1
    assert decoded_t2 == decoded_t1
    assert cleaned_out2 == output_text


def test_provenance_formatter_invalid_tag_crlf_and_deep_origin_chain() -> None:
    ref = _sample_ref("claude")
    real_ev = ReasoningSummaryEvent(summary_text="Real thought", model="opus", turn_index=1, provenance=ref)
    # H3: unclosed malformed tag must not swallow the following valid block.
    mixed = (
        'Prose with <rehitch-event v="1" kind="x" meta="NOT_VALID_BASE64"> unclosed\r\n\r\n'
        + format_rehitch_event(real_ev)
        + "\r\n\r\nFinal prose."
    )
    _, extracted, cleaned = extract_embedded_rehitch_items(mixed)
    assert extracted == [real_ev]
    assert "unclosed" in cleaned
    assert "Final prose." in cleaned

    # H3: CRLF tool metadata line decodes cleanly.
    long_name = "very_long_tool_name_" + ("x" * 60)
    emitted, meta_line = encode_tool_name("antigravity", long_name, "codex")
    assert meta_line is not None
    h, decoded, out = decode_tool_name(emitted, "codex", f"{meta_line}\r\nresult line")
    assert h == "antigravity"
    assert decoded == long_name
    assert out == "result line"

    # H3: origin escaping and 3-level recursive prior_hops flattening.
    hop1 = OriginStamp(
        source_harness="claude",
        source_session_id="s1",
        source_path="/p1",
        transferred_at="2026-12-07T00:00:00.000Z",
    )
    hop2 = OriginStamp(
        source_harness="codex",
        source_session_id="s2",
        source_path="/p2",
        transferred_at="2026-12-07T00:01:00.000Z",
        prior_hops=(hop1,),
    )
    hop3 = OriginStamp(
        source_harness="antigravity",
        source_session_id="s3</rehitch-origin>",
        source_path="/p3",
        transferred_at="2026-12-07T00:02:00.000Z",
        prior_hops=(hop2,),
    )
    block = format_origin_block(hop3, "opencode")
    origins, _, cleaned_origin = extract_embedded_rehitch_items(f"{block}\n\nHello")
    assert cleaned_origin == "Hello"
    assert [o.source_harness for o in origins] == ["claude", "codex", "antigravity"]


def test_artifact_under_an_undecodable_file_name_still_renders_as_encodable_text() -> None:
    plan = ArtifactSnapshotEvent(
        artifact_kind="plan",
        title="Plan",
        source_relpath="plans/odd-\udce9.md",
        content="# Plan",
        turn_index=0,
        provenance=_sample_ref("claude"),
    )

    block = format_rehitch_event(plan)

    assert 'source="plans/odd-\ufffd.md"' in block
    assert extract_embedded_rehitch_items(block)[1] == [plan.model_copy(update={"source_relpath": "plans/odd-\ufffd.md"})]


_HOP = OriginStamp(
    source_harness="claude",
    source_session_id="s1",
    source_path="/p1",
    transferred_at="2026-12-07T00:00:00.000Z",
)
_SWITCH = StateSwitchEvent(switch_type="model", new_value="opus", turn_index=1, provenance=_sample_ref("claude"))
_ORIGIN_OPENING = format_origin_block(_HOP, "codex").partition("\n")[0]
_EVENT_OPENING = format_rehitch_event(_SWITCH).partition("\n")[0]
_ANY_BLOCK = re.compile(
    f"(?P<origin>{_ORIGIN_OPENING}.*?</rehitch-origin>)|{_EVENT_OPENING}.*?</rehitch-event>",
    re.DOTALL,
)


@settings(derandomize=True, database=None, max_examples=1_000)
@given(
    st.lists(
        st.sampled_from(
            [_ORIGIN_OPENING, _EVENT_OPENING, "</rehitch-origin>", "</rehitch-event>", "<rehitch-event", "note"]
            + [_ORIGIN_OPENING.replace('meta="', 'meta="x'), _EVENT_OPENING.replace("state_switch", "compaction")]
        ),
        max_size=10,
    ).map("".join)
)
def test_property_exactly_the_closed_blocks_are_taken_out(text: str) -> None:
    from_origin = [block["origin"] is not None for block in _ANY_BLOCK.finditer(text)]
    assert extract_embedded_rehitch_items(text) == (
        (_HOP,) * from_origin.count(True),
        [_SWITCH] * from_origin.count(False),
        _ANY_BLOCK.sub("", text),
    )


@pytest.mark.parametrize(
    ("openings", "ending"),
    [
        pytest.param('<rehitch-origin v="1" meta="W10">' * 200_000, format_rehitch_event(_SWITCH), id="origin"),
        pytest.param(_EVENT_OPENING * 40_000, format_origin_block(_HOP, "codex"), id="event"),
        pytest.param('<rehitch-event v="1" kind="x" meta="W10">' * 80_000, "</rehitch-event>", id="unreadable"),
    ],
)
def test_message_full_of_openings_that_start_no_block_is_read_without_a_long_search(openings: str, ending: str) -> None:
    started = time.perf_counter()
    _, _, cleaned = extract_embedded_rehitch_items(openings + ending)
    assert time.perf_counter() - started < 5
    assert cleaned.startswith(openings)
