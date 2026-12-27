from rehitch.domain.exceptions import RehitchError
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import AssistantMessageEvent, StateSwitchEvent, TimelineEvent, UserMessageEvent
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.transfers import TurnRange


def _model_before(session: CanonicalSession, start: int) -> str | None:
    for event in reversed(session.events[:start]):
        if isinstance(event, StateSwitchEvent) and event.switch_type == "model":
            return event.new_value
        if isinstance(event, AssistantMessageEvent) and event.model:
            return event.model
    return session.primary_model


def describe_left_out_turns(first: int) -> str:

    """

    Say which turns are missing in front of a range.


    Parameters
    ----------
    first : int
        First turn that was kept, counted from one and not the first of the session.


    Returns
    -------
    sentence : str
        Sentence such as `Turns 1 to 9 of this session were left out.`


    Raises
    ------
    None.

    """

    return "Turn 1 of this session was left out." if first == 2 else f"Turns 1 to {first - 1} of this session were left out."


def select_turns(session: CanonicalSession, turns: TurnRange, *, leave_note: bool = True) -> CanonicalSession:

    """

    Keep a range of turns, a turn being a prompt of the user and everything up to the next one.

    Memories and the latest plan of each kind from before the range come along, because they still hold.


    Parameters
    ----------
    session : CanonicalSession
        Session to branch from. It is not changed.
    turns : TurnRange
        First and last turn to keep, counted from one.
    leave_note : bool
        Whether the first prompt that is kept says how much was left out in front of it.


    Returns
    -------
    branch : CanonicalSession
        Session that holds the chosen turns alone.


    Raises
    ------
    RehitchError
        When the session has no turn in the range.

    """

    starts = [idx for idx, event in enumerate(session.events) if isinstance(event, UserMessageEvent)]
    first, last = turns.first, min(turns.last or len(starts), len(starts))
    if first > last:
        raise RehitchError(
            f"The session has {len(starts)} turns, so --turns {turns.label()} leaves nothing. "
            "`rehitch inspect <session-id> --turns` lists them."
        )
    if first == 1 and last == len(starts):
        return session
    begin = 0 if first == 1 else starts[first - 1]
    end = len(session.events) if last == len(starts) else starts[last]
    memories = [event for event in session.events[:begin] if isinstance(event, MemorySnapshotEvent)]
    plans = {event.artifact_kind: event for event in session.events[:begin] if isinstance(event, ArtifactSnapshotEvent)}
    kept: list[TimelineEvent] = [*memories, *plans.values(), *session.events[begin:end]]
    place = len(memories) + len(plans)
    prompt = kept[place]
    if leave_note and first > 1 and isinstance(prompt, UserMessageEvent):
        note = f"[{describe_left_out_turns(first)}]"
        kept[place] = prompt.model_copy(update={"text": f"{note}\n\n{prompt.text}" if prompt.text else note})
    shifted = [event.model_copy(update={"turn_index": max(0, event.turn_index - first + 1)}) for event in kept]
    model = _model_before(session, begin) if begin else session.primary_model
    return session.model_copy(update={"events": tuple(shifted), "primary_model": model})
