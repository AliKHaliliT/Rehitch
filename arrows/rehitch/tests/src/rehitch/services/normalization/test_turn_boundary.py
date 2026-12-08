import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.domain.exceptions import EmptyTimelineError
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    InterruptedTurnEvent,
    ReasoningSummaryEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.normalization import normalize_turn_boundary


def _ref(record_index: int = 0, native_record_type: str | None = None) -> ProvenanceRef:
    return ProvenanceRef(
        source_harness="claude",
        source_session_id="sess-1",
        record_index=record_index,
        native_record_type=native_record_type,
    )


def _session(events: tuple[TimelineEvent, ...]) -> CanonicalSession:
    return CanonicalSession(
        session_id="sess-1",
        source_harness="claude",
        source_path="/workspace/sess-1.jsonl",
        source_sha256="0" * 64,
        cwd="/workspace/app",
        events=events,
        raw_record_count=len(events),
    )


def test_settled_session_is_untouched() -> None:
    events: tuple[TimelineEvent, ...] = (
        UserMessageEvent(text="Fix bug", turn_index=0, provenance=_ref(0)),
        AssistantMessageEvent(text="Fixed it.", model="sonnet", turn_index=0, provenance=_ref(1)),
    )
    bounded, discarded = normalize_turn_boundary(_session(events))
    assert discarded == 0
    assert bounded.events == events


def test_incomplete_tool_call_and_dangling_prompt_trimmed() -> None:
    events: tuple[TimelineEvent, ...] = (
        UserMessageEvent(text="Turn zero", turn_index=0, provenance=_ref(0)),
        AssistantMessageEvent(text="Turn zero done.", turn_index=0, provenance=_ref(1)),
        UserMessageEvent(text="Run tests", turn_index=1, provenance=_ref(2)),
        AssistantMessageEvent(text="Running.", turn_index=1, provenance=_ref(3)),
        ToolExchangeEvent(
            call_id="call_1",
            tool_name="Bash",
            source_harness="claude",
            arguments_json='{"cmd":"pytest"}',
            output_text="",
            is_error=True,
            turn_index=1,
            provenance=_ref(4, native_record_type="incomplete_tool_call"),
        ),
    )
    bounded, discarded = normalize_turn_boundary(_session(events))
    assert discarded == 1
    assert isinstance(bounded.events[-1], InterruptedTurnEvent)
    assert bounded.events[-1].reason == "incomplete_tool_call"
    assert bounded.events[-1].partial_tool_name == "Bash"


def test_dangling_user_prompt_raises_when_only_turn_zero() -> None:
    events: tuple[TimelineEvent, ...] = (
        UserMessageEvent(text="Hello", turn_index=0, provenance=_ref(0)),
    )
    with pytest.raises(EmptyTimelineError):
        normalize_turn_boundary(_session(events))


def test_exclude_current_turn_trims_rehitch_prompt() -> None:
    events: tuple[TimelineEvent, ...] = (
        UserMessageEvent(text="Design", turn_index=0, provenance=_ref(0)),
        AssistantMessageEvent(text="Plan ready.", turn_index=0, provenance=_ref(1)),
        UserMessageEvent(text="/rehitch --to codex", turn_index=1, provenance=_ref(2)),
        AssistantMessageEvent(text="Switching.", turn_index=1, provenance=_ref(3)),
    )
    bounded, discarded = normalize_turn_boundary(_session(events), exclude_current_turn=True)
    assert discarded == 2
    assert [ev.kind for ev in bounded.events] == [
        "user_message",
        "assistant_message",
        "interrupted_turn",
    ]
    marker = bounded.events[-1]
    assert isinstance(marker, InterruptedTurnEvent)
    assert marker.reason == "excluded_rehitch_turn"


@settings(derandomize=True, database=None, max_examples=50)
@given(
    extra_dangling=st.booleans(),
    incomplete_tool=st.booleans(),
    cutoff_reasoning=st.booleans(),
    exclude_current=st.booleans(),
)
def test_property_normalized_timeline_ends_on_settled_turn(
    extra_dangling: bool,
    incomplete_tool: bool,
    cutoff_reasoning: bool,
    exclude_current: bool,
) -> None:
    events: list[TimelineEvent] = [
        UserMessageEvent(text="Turn 0", turn_index=0, provenance=_ref(0)),
        AssistantMessageEvent(text="Reply 0", turn_index=0, provenance=_ref(1)),
    ]
    if incomplete_tool:
        events.extend(
            [
                UserMessageEvent(text="Turn 1", turn_index=1, provenance=_ref(2)),
                ReasoningSummaryEvent(summary_text="Thinking", turn_index=1, provenance=_ref(3)),
                ToolExchangeEvent(
                    call_id="c1",
                    tool_name="Read",
                    source_harness="claude",
                    arguments_json="{}",
                    output_text="",
                    is_error=True,
                    turn_index=1,
                    provenance=_ref(4, native_record_type="incomplete_tool_call"),
                ),
            ]
        )
    elif cutoff_reasoning:
        events.extend(
            [
                UserMessageEvent(text="Turn 1", turn_index=1, provenance=_ref(2)),
                ReasoningSummaryEvent(summary_text="Interrupted...", turn_index=1, provenance=_ref(3)),
            ]
        )
    elif extra_dangling:
        events.append(UserMessageEvent(text="/rehitch now", turn_index=1, provenance=_ref(2)))

    bounded, _ = normalize_turn_boundary(_session(tuple(events)), exclude_current_turn=exclude_current)
    conv = [
        ev
        for ev in bounded.events
        if isinstance(ev, (UserMessageEvent, AssistantMessageEvent, ToolExchangeEvent))
    ]
    assert len(conv) >= 2
    assert isinstance(conv[-1], AssistantMessageEvent)
    for ev in conv:
        assert not (
            isinstance(ev, ToolExchangeEvent)
            and ev.is_error
            and ev.provenance.native_record_type == "incomplete_tool_call"
        )


def test_turn_boundary_strict_mode_claude_wrapper_multi_dangling_and_mid_turn_tools() -> None:
    from rehitch.domain.exceptions import TurnBoundaryError

    # H4: strict=True raises TurnBoundaryError instead of truncating unsettled tails.
    dangling_session = _session(
        (
            UserMessageEvent(text="Turn 0", turn_index=0, provenance=_ref(0)),
            AssistantMessageEvent(text="Reply 0", turn_index=0, provenance=_ref(1)),
            UserMessageEvent(text="Unanswered 1", turn_index=1, provenance=_ref(2)),
            UserMessageEvent(text="Unanswered 2", turn_index=2, provenance=_ref(3)),
        )
    )
    with pytest.raises(TurnBoundaryError):
        normalize_turn_boundary(dangling_session, strict=True)

    # H1: multiple consecutive dangling prompts are all trimmed in a loop.
    trimmed_multi, discarded_multi = normalize_turn_boundary(dangling_session)
    assert discarded_multi == 2
    assert [ev.kind for ev in trimmed_multi.events] == [
        "user_message",
        "assistant_message",
        "interrupted_turn",
        "interrupted_turn",
    ]

    # H1: Claude Code's XML-wrapped slash command triggers exclude_current_turn.
    wrapped_rehitch = _session(
        (
            UserMessageEvent(text="Turn 0", turn_index=0, provenance=_ref(0)),
            AssistantMessageEvent(text="Done", turn_index=0, provenance=_ref(1)),
            UserMessageEvent(text="<command-name>/rehitch</command-name> codex", turn_index=1, provenance=_ref(2)),
            AssistantMessageEvent(text="Running rehitch", turn_index=1, provenance=_ref(3)),
        )
    )
    trimmed_wrap, disc_wrap = normalize_turn_boundary(wrapped_rehitch, exclude_current_turn=True)
    assert disc_wrap == 2
    assert isinstance(trimmed_wrap.events[-1], InterruptedTurnEvent)
    assert trimmed_wrap.events[-1].reason == "excluded_rehitch_turn"

    # H1: earlier failed tool inside a settled turn is NOT falsely wiped.
    settled_with_earlier_incomplete = _session(
        (
            UserMessageEvent(text="Try command", turn_index=0, provenance=_ref(0)),
            ToolExchangeEvent(
                call_id="old_c",
                tool_name="Bash",
                source_harness="claude",
                arguments_json="{}",
                output_text="",
                is_error=True,
                turn_index=0,
                provenance=_ref(1, native_record_type="incomplete_tool_call"),
            ),
            AssistantMessageEvent(text="Recovered and succeeded.", turn_index=0, provenance=_ref(2)),
        )
    )
    kept_settled, disc_settled = normalize_turn_boundary(settled_with_earlier_incomplete)
    assert disc_settled == 0
    assert len(kept_settled.events) == 3

    # H1: a turn ending on a completed ToolExchangeEvent is considered settled.
    completed_tool_tail = _session(
        (
            UserMessageEvent(text="Run check", turn_index=0, provenance=_ref(0)),
            AssistantMessageEvent(text="Running.", turn_index=0, provenance=_ref(1)),
            UserMessageEvent(text="Run again", turn_index=1, provenance=_ref(2)),
            ToolExchangeEvent(
                call_id="ok_c",
                tool_name="Bash",
                source_harness="claude",
                arguments_json="{}",
                output_text="0 failures",
                is_error=False,
                turn_index=1,
                provenance=_ref(3, native_record_type="tool_result"),
            ),
        )
    )
    kept_tool, disc_tool = normalize_turn_boundary(completed_tool_tail)
    assert disc_tool == 0
    assert len(kept_tool.events) == 4
