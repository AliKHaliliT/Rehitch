import re

from rehitch.domain.exceptions import EmptyTimelineError
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    InterruptedTurnEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.sessions import CanonicalSession

_REHITCH_TRIGGER_RE = re.compile(
    r"(?:^|\s)/rehitch\b|\brehitch\s+(?:transfer|switch|continue)\b|\buse\s+the\s+rehitch\s+skill\b",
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


def _turn_has_assistant(turn: list[TimelineEvent]) -> bool:
    return any(isinstance(ev, AssistantMessageEvent) for ev in turn)


def _incomplete_tool_tail_index(turn: list[TimelineEvent]) -> int | None:
    for idx in range(len(turn) - 1, -1, -1):
        ev = turn[idx]
        if (
            isinstance(ev, ToolExchangeEvent)
            and ev.is_error
            and ev.provenance.native_record_type == "incomplete_tool_call"
        ):
            return idx
    return None


def _trim_incomplete_tool_in_last_turn(
    turns: list[list[TimelineEvent]],
) -> tuple[list[list[TimelineEvent]], InterruptedTurnEvent | None, int]:
    if not turns:
        return turns, None, 0
    last_turn = turns[-1]
    bad_idx = _incomplete_tool_tail_index(last_turn)
    if bad_idx is None:
        return turns, None, 0
    bad_event = last_turn[bad_idx]
    if not isinstance(bad_event, ToolExchangeEvent):
        return turns, None, 0
    keep_until = 0
    for idx in range(bad_idx - 1, -1, -1):
        if isinstance(last_turn[idx], AssistantMessageEvent):
            keep_until = idx + 1
            break
    if keep_until == 0:
        discarded_count = len(last_turn)
        turns.pop()
        prev_turn_idx = turns[-1][-1].turn_index if turns else 0
    else:
        discarded_count = len(last_turn) - keep_until
        turns[-1] = last_turn[:keep_until]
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


def _trim_unsettled_final_turn(
    turns: list[list[TimelineEvent]],
) -> tuple[list[list[TimelineEvent]], InterruptedTurnEvent | None, int]:
    if not turns:
        return turns, None, 0
    last_turn = turns[-1]
    if _turn_has_assistant(last_turn):
        last_conv = next(
            (
                ev
                for ev in reversed(last_turn)
                if isinstance(ev, (UserMessageEvent, AssistantMessageEvent, ToolExchangeEvent))
            ),
            None,
        )
        if not isinstance(last_conv, UserMessageEvent):
            return turns, None, 0
    removed = turns.pop()
    first = removed[0]
    if not isinstance(first, UserMessageEvent):
        return turns, None, len(removed)
    prev_turn_idx = turns[-1][-1].turn_index if turns else 0
    has_partial_steps = len(removed) > 1
    marker = InterruptedTurnEvent(
        reason="streaming_cutoff" if has_partial_steps else "dangling_user_prompt",
        discarded_event_count=len(removed),
        partial_user_preview=first.text[:200],
        timestamp=first.timestamp,
        turn_index=prev_turn_idx,
        provenance=first.provenance,
    )
    return turns, marker, len(removed)


def _has_settled_timeline(events: list[TimelineEvent]) -> bool:
    has_user = any(isinstance(ev, UserMessageEvent) for ev in events)
    has_assistant = any(isinstance(ev, AssistantMessageEvent) for ev in events)
    return has_user and has_assistant


def normalize_turn_boundary(
    session: CanonicalSession,
    exclude_current_turn: bool = False,
) -> tuple[CanonicalSession, int]:

    """

    Trim unsettled trailing turns and incomplete tool calls so replay ends cleanly.


    Parameters
    ----------
    session : CanonicalSession
        Canonical timeline parsed from the source harness store.
    exclude_current_turn : bool
        When true, trim the active final turn when it invoked `/rehitch` or lacks completion.


    Returns
    -------
    normalized : tuple[CanonicalSession, int]
        Updated session ending on a settled turn and count of discarded raw events.


    Raises
    ------
    EmptyTimelineError
        When no complete user and assistant exchange remains after trimming.

    """

    preamble, turns = _partition_turns(session.events)
    markers: list[InterruptedTurnEvent] = []
    discarded_total = 0

    if turns and exclude_current_turn and (
        _is_rehitch_invocation_turn(turns[-1]) or not _turn_has_assistant(turns[-1])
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
        markers.append(tool_marker)
        discarded_total += tool_discarded

    turns, tail_marker, tail_discarded = _trim_unsettled_final_turn(turns)
    if tail_marker is not None:
        markers.append(tail_marker)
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
