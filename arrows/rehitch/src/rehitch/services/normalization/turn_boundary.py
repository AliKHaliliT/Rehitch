import re

from rehitch.domain.exceptions import EmptyTimelineError, TurnBoundaryError
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    InterruptedTurnEvent,
    ReasoningSummaryEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.sessions import CanonicalSession

_REHITCH_TRIGGER_RE = re.compile(
    r"(?:^|[\s>])/rehitch\b|\brehitch\s+(?:transfer|switch|continue|to)\b|\b(?:use|run)\s+the\s+rehitch\s+skill\b",
    re.IGNORECASE,
)


def _partition_turns(
    events: tuple[TimelineEvent, ...],
) -> tuple[list[TimelineEvent], list[list[TimelineEvent]]]:
    preamble: list[TimelineEvent] = []
    turns: list[list[TimelineEvent]] = []
    for event in events:
        if isinstance(event, UserMessageEvent):
            turns.append([event])
        elif turns:
            turns[-1].append(event)
        else:
            preamble.append(event)
    return preamble, turns


def _is_rehitch_invocation_turn(turn: list[TimelineEvent]) -> bool:
    if not turn or not isinstance(turn[0], UserMessageEvent):
        return False
    return bool(_REHITCH_TRIGGER_RE.search(turn[0].text))


def _is_incomplete_tool(ev: TimelineEvent) -> bool:
    return (
        isinstance(ev, ToolExchangeEvent)
        and ev.is_error
        and ev.provenance.native_record_type == "incomplete_tool_call"
    )


def _is_completed_tool(ev: TimelineEvent) -> bool:
    return isinstance(ev, ToolExchangeEvent) and not _is_incomplete_tool(ev)


def _turn_is_settled(turn: list[TimelineEvent]) -> bool:
    return any(isinstance(ev, AssistantMessageEvent) or _is_completed_tool(ev) for ev in turn)


def _trailing_incomplete_tool_start(turn: list[TimelineEvent]) -> tuple[int, ToolExchangeEvent] | None:
    first_bad: int | None = None
    last_bad_ev: ToolExchangeEvent | None = None
    for idx in range(len(turn) - 1, -1, -1):
        ev = turn[idx]
        if _is_incomplete_tool(ev) and isinstance(ev, ToolExchangeEvent):
            first_bad = idx
            if last_bad_ev is None:
                last_bad_ev = ev
        elif isinstance(ev, AssistantMessageEvent) or _is_completed_tool(ev) or isinstance(ev, UserMessageEvent):
            break
    if first_bad is None or last_bad_ev is None:
        return None
    return first_bad, last_bad_ev


def _trim_incomplete_tool_in_last_turn(
    turns: list[list[TimelineEvent]],
) -> tuple[list[list[TimelineEvent]], InterruptedTurnEvent | None, int]:
    if not turns:
        return turns, None, 0
    last_turn = turns[-1]
    found = _trailing_incomplete_tool_start(last_turn)
    if found is None:
        return turns, None, 0
    cut_idx, bad_event = found
    while cut_idx > 1 and isinstance(last_turn[cut_idx - 1], ReasoningSummaryEvent):
        cut_idx -= 1
    kept_prefix = last_turn[:cut_idx]
    if cut_idx <= 1 or not _turn_is_settled(kept_prefix):
        discarded_count = len(last_turn)
        turns.pop()
        prev_turn_idx = turns[-1][-1].turn_index if turns else 0
    else:
        discarded_count = len(last_turn) - cut_idx
        turns[-1] = kept_prefix
        prev_turn_idx = turns[-1][-1].turn_index
    marker = InterruptedTurnEvent(
        reason="incomplete_tool_call",
        discarded_event_count=discarded_count,
        partial_tool_name=bad_event.tool_name,
        timestamp=bad_event.timestamp,
        turn_index=prev_turn_idx,
        provenance=bad_event.provenance,
    )
    return turns, marker, discarded_count


def _trim_unsettled_final_turns(
    turns: list[list[TimelineEvent]],
) -> tuple[list[list[TimelineEvent]], list[InterruptedTurnEvent], int]:
    markers: list[InterruptedTurnEvent] = []
    discarded_total = 0
    while turns and not _turn_is_settled(turns[-1]):
        removed = turns.pop()
        discarded_total += len(removed)
        first = removed[0]
        if not isinstance(first, UserMessageEvent):
            continue
        prev_turn_idx = turns[-1][-1].turn_index if turns else 0
        has_partial_steps = any(
            isinstance(ev, (ReasoningSummaryEvent, ToolExchangeEvent, AssistantMessageEvent))
            for ev in removed[1:]
        )
        markers.append(
            InterruptedTurnEvent(
                reason="streaming_cutoff" if has_partial_steps else "dangling_user_prompt",
                discarded_event_count=len(removed),
                partial_user_preview=first.text[:200],
                timestamp=first.timestamp,
                turn_index=prev_turn_idx,
                provenance=first.provenance,
            )
        )
    return turns, markers, discarded_total


def _has_settled_timeline(events: list[TimelineEvent]) -> bool:
    has_user = any(isinstance(ev, UserMessageEvent) for ev in events)
    has_assistant = any(isinstance(ev, AssistantMessageEvent) for ev in events)
    return has_user and has_assistant


def normalize_turn_boundary(
    session: CanonicalSession,
    exclude_current_turn: bool = False,
    strict: bool = False,
) -> tuple[CanonicalSession, int]:

    """

    Trim unsettled trailing turns and incomplete tool calls so replay ends cleanly.


    Parameters
    ----------
    session : CanonicalSession
        Canonical timeline parsed from the source harness store.
    exclude_current_turn : bool
        When true, trim the active final turn when it invoked `/rehitch` or lacks completion.
    strict : bool
        When true, refuse unsettled sessions with `TurnBoundaryError` instead of truncating.


    Returns
    -------
    normalized : tuple[CanonicalSession, int]
        Updated session ending on a settled turn and count of discarded raw events.


    Raises
    ------
    EmptyTimelineError
        When no complete user and assistant exchange remains after trimming.
    TurnBoundaryError
        When `strict` is `True` and an unsettled trailing turn or incomplete tool call is present.

    """

    preamble, turns = _partition_turns(session.events)
    markers: list[InterruptedTurnEvent] = []
    discarded_total = 0

    if turns and exclude_current_turn and (
        _is_rehitch_invocation_turn(turns[-1]) or not _turn_is_settled(turns[-1])
    ):
        removed = turns.pop()
        discarded_total += len(removed)
        first = removed[0]
        prev_idx = turns[-1][-1].turn_index if turns else 0
        preview = first.text[:200] if isinstance(first, UserMessageEvent) else None
        markers.append(
            InterruptedTurnEvent(
                reason="excluded_rehitch_turn",
                discarded_event_count=len(removed),
                partial_user_preview=preview,
                timestamp=first.timestamp,
                turn_index=prev_idx,
                provenance=first.provenance,
            )
        )

    turns, tool_marker, tool_discarded = _trim_incomplete_tool_in_last_turn(turns)
    if tool_marker is not None:
        if strict:
            raise TurnBoundaryError(
                f"Strict mode refused session with incomplete trailing tool '{tool_marker.partial_tool_name}'."
            )
        markers.append(tool_marker)
        discarded_total += tool_discarded

    turns, tail_markers, tail_discarded = _trim_unsettled_final_turns(turns)
    if tail_markers:
        if strict:
            raise TurnBoundaryError(
                f"Strict mode refused session with unsettled trailing turn ({tail_markers[0].reason})."
            )
        markers.extend(tail_markers)
        discarded_total += tail_discarded

    rebuilt: list[TimelineEvent] = [*preamble]
    for turn in turns:
        rebuilt.extend(turn)
    if not _has_settled_timeline(rebuilt):
        raise EmptyTimelineError(
            "Zero settled user and assistant exchanges remain after turn-boundary normalization."
        )
    rebuilt.extend(markers)
    return session.model_copy(update={"events": tuple(rebuilt)}), discarded_total
