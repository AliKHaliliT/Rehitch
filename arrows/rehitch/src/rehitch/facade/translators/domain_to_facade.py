from rehitch.domain.exceptions import EmptyTimelineError
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOutcome
from rehitch.facade.schemas import (
    SessionInspectReport,
    SessionSummaryReport,
    TransferCountsReport,
    TransferReport,
    VerificationSummaryReport,
)
from rehitch.services.normalization import estimate_event_tokens, normalize_turn_boundary


def descriptor_to_report(descriptor: SessionDescriptor) -> SessionSummaryReport:

    """

    Translate a domain `SessionDescriptor` into its public `SessionSummaryReport`.


    Parameters
    ----------
    descriptor : SessionDescriptor
        Domain session metadata row.


    Returns
    -------
    SessionSummaryReport
        Public facade session summary carrying identical fields.


    Raises
    ------
    None.

    """

    return SessionSummaryReport(
        session_id=descriptor.session_id,
        harness=descriptor.harness,
        source_path=descriptor.source_path,
        cwd=descriptor.cwd,
        title=descriptor.title,
        primary_model=descriptor.primary_model,
        started_at=descriptor.started_at,
        updated_at=descriptor.updated_at,
        byte_size=descriptor.byte_size,
        is_subagent=descriptor.is_subagent,
        parent_session_id=descriptor.parent_session_id,
    )


def _format_preview_line(ev: TimelineEvent) -> str:
    if isinstance(ev, UserMessageEvent):
        return f"T{ev.turn_index} user: {ev.text[:120]}"
    if isinstance(ev, AssistantMessageEvent):
        return f"T{ev.turn_index} assistant: {ev.text[:120]}"
    if isinstance(ev, ToolExchangeEvent):
        return f"T{ev.turn_index} tool {ev.source_harness}:{ev.tool_name} -> err={ev.is_error}"
    return f"T{ev.turn_index} {ev.kind}"


def _collect_models(session: CanonicalSession) -> tuple[str, ...]:
    models: list[str] = []
    if session.primary_model:
        models.append(session.primary_model)
    for ev in session.events:
        candidate: str | None = None
        if isinstance(ev, AssistantMessageEvent):
            candidate = ev.model
        elif isinstance(ev, StateSwitchEvent) and ev.switch_type == "model":
            candidate = ev.new_value
        if candidate and candidate not in models:
            models.append(candidate)
    return tuple(models)


def session_to_inspect_report(
    session: CanonicalSession,
    *,
    include_preview: bool = False,
) -> SessionInspectReport:

    """

    Compute a structural inspection summary across one `CanonicalSession`.


    Parameters
    ----------
    session : CanonicalSession
        Loaded canonical session timeline.
    include_preview : bool
        Whether short per-event labels should be included alongside structural counts.


    Returns
    -------
    SessionInspectReport
        Counts, token estimate, model history, and boundary-trim status.


    Raises
    ------
    None.

    """

    needs_trim = False
    try:
        _, trimmed = normalize_turn_boundary(session, exclude_current_turn=False)
        needs_trim = trimmed > 0
    except EmptyTimelineError:
        needs_trim = True

    preview = tuple(_format_preview_line(ev) for ev in session.events[:25]) if include_preview else ()
    return SessionInspectReport(
        session_id=session.session_id,
        harness=session.source_harness,
        source_path=session.source_path,
        cwd=session.cwd,
        title=session.title,
        primary_model=session.primary_model,
        models_used=_collect_models(session),
        user_turns=sum(1 for ev in session.events if isinstance(ev, UserMessageEvent)),
        assistant_turns=sum(1 for ev in session.events if isinstance(ev, AssistantMessageEvent)),
        tool_exchanges=sum(1 for ev in session.events if isinstance(ev, ToolExchangeEvent)),
        reasoning_summaries=sum(
            1 for ev in session.events if isinstance(ev, ReasoningSummaryEvent) and bool(ev.summary_text)
        ),
        state_switches=sum(1 for ev in session.events if isinstance(ev, StateSwitchEvent)),
        subagent_runs=sum(1 for ev in session.events if isinstance(ev, SubagentRunEvent)),
        artifacts=sum(1 for ev in session.events if isinstance(ev, ArtifactSnapshotEvent)),
        memories=sum(1 for ev in session.events if isinstance(ev, MemorySnapshotEvent)),
        compactions=sum(1 for ev in session.events if isinstance(ev, CompactionEvent)),
        estimated_tokens=sum(estimate_event_tokens(ev) for ev in session.events),
        needs_boundary_trim=needs_trim,
        origin_hops=len(session.origin_chain),
        preview_events=preview,
    )


def outcome_to_transfer_report(outcome: TransferOutcome) -> TransferReport:

    """

    Translate a domain `TransferOutcome` losslessly into its public `TransferReport`.


    Parameters
    ----------
    outcome : TransferOutcome
        Completed or dry-run domain transfer result.


    Returns
    -------
    TransferReport
        Lossless public transfer summary preserving all counts and verification warnings.


    Raises
    ------
    None.

    """

    c = outcome.counts
    v = outcome.verification
    return TransferReport(
        source_session_id=outcome.source_session_id,
        source_harness=outcome.source_harness,
        target_harness=outcome.target_harness,
        target_session_id=outcome.target_session_id,
        target_path=outcome.target_path,
        sidecar_paths=outcome.sidecar_paths,
        archive_path=outcome.archive_path,
        effective_cwd=outcome.effective_cwd,
        resume_command=outcome.resume_command,
        dry_run=outcome.dry_run,
        estimated_tokens=outcome.estimated_tokens,
        counts=TransferCountsReport(
            user_messages=c.user_messages,
            assistant_messages=c.assistant_messages,
            tool_exchanges=c.tool_exchanges,
            reasoning_summaries_inlined=c.reasoning_summaries_inlined,
            opaque_signatures_stripped=c.opaque_signatures_stripped,
            state_switches_preserved=c.state_switches_preserved,
            subagent_runs_inlined=c.subagent_runs_inlined,
            artifacts_materialized=c.artifacts_materialized,
            memories_carried=c.memories_carried,
            compactions_emitted=c.compactions_emitted,
            interrupted_events_trimmed=c.interrupted_events_trimmed,
        ),
        verification=VerificationSummaryReport(
            verified=v.verified,
            expected_user_turns=v.expected_user_turns,
            actual_user_turns=v.actual_user_turns,
            expected_assistant_turns=v.expected_assistant_turns,
            actual_assistant_turns=v.actual_assistant_turns,
            expected_tool_exchanges=v.expected_tool_exchanges,
            actual_tool_exchanges=v.actual_tool_exchanges,
            expected_rehitch_events=v.expected_rehitch_events,
            actual_rehitch_events=v.actual_rehitch_events,
            warnings=v.warnings,
        ),
    )
