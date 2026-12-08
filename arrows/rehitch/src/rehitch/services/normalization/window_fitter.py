import json

from rehitch.domain.interfaces import ITransactionJournal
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
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.formatting import format_rehitch_event

_PATH_ARG_KEYS = frozenset(
    {
        "path",
        "file_path",
        "TargetFile",
        "AbsolutePath",
        "SearchPath",
        "DirectoryPath",
        "TargetDirectory",
        "Uri",
        "cwd",
        "workdir",
        "directory",
        "notebook_path",
    }
)


def _serialized_text_bytes(event: TimelineEvent) -> int:
    if isinstance(event, UserMessageEvent) and event.attachments:
        stripped_user = event.model_copy(update={"attachments": ()})
        return len(stripped_user.model_dump_json().encode("utf-8"))
    if isinstance(event, ToolExchangeEvent) and event.output_attachments:
        stripped_tool = event.model_copy(update={"output_attachments": ()})
        return len(stripped_tool.model_dump_json().encode("utf-8"))
    return len(event.model_dump_json().encode("utf-8"))


def estimate_event_tokens(event: TimelineEvent) -> int:

    """

    Estimate target context tokens consumed by one canonical timeline event.


    Parameters
    ----------
    event : TimelineEvent
        Canonical timeline event to measure offline.


    Returns
    -------
    tokens : int
        Conservative token count derived from non-binary UTF-8 byte length plus 512 per attachment.


    Raises
    ------
    None.

    """

    raw_bytes = _serialized_text_bytes(event)
    tokens = max(1, raw_bytes // 4) + 8
    if isinstance(event, UserMessageEvent):
        tokens += 512 * len(event.attachments)
    elif isinstance(event, ToolExchangeEvent):
        tokens += 512 * len(event.output_attachments)
    return tokens


def _markdown_fence(body: str) -> str:
    fence = "```"
    while fence in body:
        fence += "`"
    return fence


def _format_archive_entry(event: TimelineEvent) -> str:
    if isinstance(event, UserMessageEvent):
        att_note = f"\n\n*(Attachments: {len(event.attachments)})*" if event.attachments else ""
        return f"### Turn {event.turn_index} · User\n\n{event.text}{att_note}\n"
    if isinstance(event, AssistantMessageEvent):
        model_info = f" ({event.model})" if event.model else ""
        return f"### Turn {event.turn_index} · Assistant{model_info}\n\n{event.text}\n"
    if isinstance(event, ToolExchangeEvent):
        status = "ERROR" if event.is_error else "OK"
        fence = _markdown_fence(event.output_text)
        return (
            f"### Turn {event.turn_index} · Tool `{event.tool_name}` [{status}]\n\n"
            f"- Call ID: `{event.call_id}`\n"
            f"- Arguments: `{event.arguments_json}`\n\n"
            f"{fence}\n{event.output_text}\n{fence}\n"
        )
    return f"### Turn {event.turn_index} · `{event.kind}`\n\n{format_rehitch_event(event)}\n"


def render_full_archive_markdown(session: CanonicalSession) -> str:

    """

    Format the complete unfitted timeline as standalone archival Markdown.


    Parameters
    ----------
    session : CanonicalSession
        Full canonical session recorded before window-fit compaction.


    Returns
    -------
    markdown : str
        Complete human- and agent-readable session archive text.


    Raises
    ------
    None.

    """

    header = [
        f"# Full Session Archive: {session.session_id}",
        "",
        f"- Source harness: `{session.source_harness}`",
        f"- Source path: `{session.source_path}`",
        f"- Workspace CWD: `{session.cwd or 'unknown'}`",
        f"- Primary model: `{session.primary_model or 'unknown'}`",
        "",
        "---",
        "",
    ]
    body = [_format_archive_entry(event) for event in session.events]
    return "\n".join([*header, *body])


def _extract_touched_paths(events: list[TimelineEvent]) -> list[str]:
    paths: set[str] = set()
    for ev in events:
        if not isinstance(ev, ToolExchangeEvent):
            continue
        try:
            loaded = json.loads(ev.arguments_json)
        except ValueError:
            continue
        if not isinstance(loaded, dict):
            continue
        for key in _PATH_ARG_KEYS:
            val = loaded.get(key)
            if isinstance(val, str) and val.strip():
                paths.add(val.strip())
        raw_paths = loaded.get("paths")
        if isinstance(raw_paths, list):
            paths.update(p.strip() for p in raw_paths if isinstance(p, str) and p.strip())
    return sorted(paths)


def _turn_zero_head_indices(events: tuple[TimelineEvent, ...]) -> tuple[set[int], int]:
    head: set[int] = set()
    user_count = 0
    seen_first_assistant = False
    head_end = 0
    for idx, ev in enumerate(events):
        if isinstance(ev, UserMessageEvent):
            user_count += 1
            if user_count == 1:
                head.add(idx)
                head_end = idx + 1
            else:
                break
        elif user_count == 0 and isinstance(ev, (MemorySnapshotEvent, ArtifactSnapshotEvent)):
            head.add(idx)
            head_end = idx + 1
        elif user_count == 1 and isinstance(ev, AssistantMessageEvent) and not seen_first_assistant:
            head.add(idx)
            seen_first_assistant = True
            head_end = idx + 1
    return head, head_end


def _recent_tail_indices(
    events: tuple[TimelineEvent, ...],
    head_end: int,
    tail_budget: int,
) -> set[int]:
    turn_ranges: list[list[int]] = []
    for idx in range(head_end, len(events)):
        ev = events[idx]
        if isinstance(ev, UserMessageEvent) or not turn_ranges:
            turn_ranges.append([idx])
        else:
            turn_ranges[-1].append(idx)

    kept_tail: set[int] = set()
    used_tokens = 0
    for indices in reversed(turn_ranges):
        if not any(isinstance(events[i], UserMessageEvent) for i in indices):
            if kept_tail:
                break
        group_tokens = sum(estimate_event_tokens(events[i]) for i in indices)
        if kept_tail and used_tokens + group_tokens > tail_budget:
            break
        kept_tail.update(indices)
        used_tokens += group_tokens
    return kept_tail


def _latest_artifact_indices(events: tuple[TimelineEvent, ...]) -> set[int]:
    latest_by_kind: dict[str, int] = {}
    for idx, ev in enumerate(events):
        if isinstance(ev, ArtifactSnapshotEvent):
            latest_by_kind[ev.artifact_kind] = idx
    return set(latest_by_kind.values())


def _build_compaction_summary(
    evicted: list[TimelineEvent],
    archive_path: str,
) -> str:
    min_turn = min(ev.turn_index for ev in evicted)
    max_turn = max(ev.turn_index for ev in evicted)
    lines = [
        f"Compacted turns {min_turn} through {max_turn} ({len(evicted)} events archived).",
        f"Full transcript archive: {archive_path}",
    ]
    touched = _extract_touched_paths(evicted)
    if touched:
        shown = ", ".join(touched[:25])
        extra = f" (+{len(touched) - 25} more)" if len(touched) > 25 else ""
        lines.append(f"Touched paths: {shown}{extra}")
    subagents = [ev for ev in evicted if isinstance(ev, SubagentRunEvent)]
    if subagents:
        parts: list[str] = []
        for sub in subagents[:10]:
            excerpt = " ".join(sub.final_output.split())[:80]
            detail = f": {excerpt}" if excerpt else ""
            parts.append(f"{sub.role_or_name} ({sub.status}){detail}")
        extra_s = f"; +{len(subagents) - 10} more" if len(subagents) > 10 else ""
        lines.append("Subagent runs compacted: " + "; ".join(parts) + extra_s)
    return "\n".join(lines)


def fit_to_target_window(
    session: CanonicalSession,
    max_tokens: int,
    journal: ITransactionJournal,
) -> tuple[CanonicalSession, str | None, int]:

    """

    Fit an overflowing session inside `max_tokens` offline while archiving complete history.


    Parameters
    ----------
    session : CanonicalSession
        Boundary-normalized canonical session to size against the target window.
    max_tokens : int
        Maximum estimated token budget permitted for native emission.
    journal : ITransactionJournal
        Transaction journal storing the full Markdown overflow archive when compacted.


    Returns
    -------
    fitted : tuple[CanonicalSession, str | None, int]
        Window-fitted session, archive path if overflowed and compacted, and estimated fitted token count.


    Raises
    ------
    None.

    """

    total_tokens = sum(estimate_event_tokens(ev) for ev in session.events)
    if total_tokens <= max_tokens:
        return session, None, total_tokens

    head_indices, head_end = _turn_zero_head_indices(session.events)
    latest_artifacts = _latest_artifact_indices(session.events)
    head_tokens = sum(estimate_event_tokens(session.events[i]) for i in head_indices)
    tail_budget = max(1, min(int(max_tokens * 0.65), max(1, max_tokens - head_tokens - 128)))
    tail_indices = _recent_tail_indices(session.events, head_end, tail_budget)
    tail_start = min(tail_indices) if tail_indices else len(session.events)

    kept_head: list[TimelineEvent] = []
    preserved_middle: list[TimelineEvent] = []
    evicted: list[TimelineEvent] = []
    kept_tail: list[TimelineEvent] = []

    for idx, ev in enumerate(session.events):
        if idx in head_indices:
            kept_head.append(ev)
        elif idx >= tail_start and idx in tail_indices:
            kept_tail.append(ev)
        elif isinstance(ev, (StateSwitchEvent, MemorySnapshotEvent)) or idx in latest_artifacts:
            preserved_middle.append(ev)
        else:
            evicted.append(ev)

    if not evicted:
        return session, None, total_tokens

    markdown = render_full_archive_markdown(session)
    archive_path = journal.write_archive(f"{session.session_id}-overflow.md", markdown)

    compaction = CompactionEvent(
        summary_text=_build_compaction_summary(evicted, archive_path),
        archive_path=archive_path,
        auto=True,
        turn_index=evicted[-1].turn_index,
        provenance=evicted[0].provenance,
    )
    fitted_events = (*kept_head, *preserved_middle, compaction, *kept_tail)
    fitted_session = session.model_copy(update={"events": fitted_events})
    fitted_tokens = sum(estimate_event_tokens(ev) for ev in fitted_events)
    return fitted_session, archive_path, fitted_tokens
