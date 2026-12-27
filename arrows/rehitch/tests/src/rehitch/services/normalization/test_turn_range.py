import pytest

from rehitch.domain.exceptions import RehitchError
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import AssistantMessageEvent, StateSwitchEvent, TimelineEvent, UserMessageEvent
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.transfers import TurnRange
from rehitch.services.normalization import select_turns

REF = ProvenanceRef(source_harness="claude", source_session_id="s", record_index=0)


def _session(turns: int = 5) -> CanonicalSession:
    memory = MemorySnapshotEvent(
        scope="project", category="project", title="M", content="Rule", source_path="M.md", turn_index=0, provenance=REF
    )
    events: list[TimelineEvent] = [memory]
    for number in range(1, turns + 1):
        index = number - 1
        events.append(UserMessageEvent(text=f"Ask {number}", turn_index=index, provenance=REF))
        if number <= 2:
            plan = ArtifactSnapshotEvent(
                artifact_kind="plan",
                title="plan.md",
                content=f"Plan {number}",
                source_relpath="plan.md",
                turn_index=index,
                provenance=REF,
            )
            events.append(plan)
        if number == 2:
            events.append(StateSwitchEvent(switch_type="model", new_value="m2", turn_index=index, provenance=REF))
        events.append(AssistantMessageEvent(text=f"Say {number}", turn_index=index, provenance=REF))
    return CanonicalSession(
        session_id="s", source_harness="claude", source_path="/s", source_sha256="a" * 64, primary_model="m1",
        events=tuple(events), raw_record_count=1,
    )


def _spoken(session: CanonicalSession) -> list[str]:
    return [ev.text for ev in session.events if isinstance(ev, (UserMessageEvent, AssistantMessageEvent))]


def test_range_keeps_its_turns_with_the_memories_and_the_latest_plan_from_before_it() -> None:
    branch = select_turns(_session(), TurnRange(first=3, last=4))
    assert _spoken(branch) == ["[Turns 1 to 2 of this session were left out.]\n\nAsk 3", "Say 3", "Ask 4", "Say 4"]
    assert [ev.content for ev in branch.events if isinstance(ev, (MemorySnapshotEvent, ArtifactSnapshotEvent))] == ["Rule", "Plan 2"]
    assert branch.primary_model == "m2"
    assert [ev.turn_index for ev in branch.events if isinstance(ev, UserMessageEvent)] == [0, 1]


@pytest.mark.parametrize(
    ("first", "last", "spoken"),
    [
        (1, 1, ["Ask 1", "Say 1"]),
        (2, 2, ["[Turn 1 of this session was left out.]\n\nAsk 2", "Say 2"]),
        (5, None, ["[Turns 1 to 4 of this session were left out.]\n\nAsk 5", "Say 5"]),
        (4, 99, ["[Turns 1 to 3 of this session were left out.]\n\nAsk 4", "Say 4", "Ask 5", "Say 5"]),
    ],
)
def test_range_can_be_one_turn_or_open_or_longer_than_the_session(first: int, last: int | None, spoken: list[str]) -> None:
    assert _spoken(select_turns(_session(), TurnRange(first=first, last=last))) == spoken


def test_range_of_the_whole_session_changes_nothing_and_one_beyond_it_is_refused() -> None:
    session = _session()
    assert select_turns(session, TurnRange(first=1, last=5)) is session
    with pytest.raises(RehitchError, match="has 5 turns"):
        select_turns(session, TurnRange(first=6))
