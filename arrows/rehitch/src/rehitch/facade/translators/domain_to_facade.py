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
from rehitch.domain.schemas.bundles import (
    BundleManifest,
    ExportOutcome,
    GitContextHint,
    ImportOutcome,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import (
    TransferOutcome,
    TransformationCounts,
    VerificationReport,
)
from rehitch.domain.schemas.upkeep import CleanOutcome
from rehitch.facade.schemas import (
    BundleInspectReport,
    CleanReport,
    EarlierCopyReport,
    ExportReport,
    GitContextReport,
    ImportReport,
    SessionInspectReport,
    SessionSummaryReport,
    StoredFileReport,
    TransferCountsReport,
    TransferReport,
    TurnReport,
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


def _list_turns(session: CanonicalSession) -> tuple[TurnReport, ...]:
    turns: list[TurnReport] = []
    for event in session.events:
        if isinstance(event, UserMessageEvent):
            prompt = " ".join(event.text.split())
            shown = prompt if len(prompt) <= 80 else f"{prompt[:77]}..."
            turns.append(TurnReport(number=len(turns) + 1, prompt=shown or "(no text)"))
        elif isinstance(event, ToolExchangeEvent) and turns:
            turns[-1] = turns[-1].model_copy(update={"tool_exchanges": turns[-1].tool_exchanges + 1})
    return tuple(turns)


def session_to_inspect_report(
    session: CanonicalSession,
    *,
    include_preview: bool = False,
    list_turns: bool = False,
) -> SessionInspectReport:

    """

    Compute a structural inspection summary across one `CanonicalSession`.


    Parameters
    ----------
    session : CanonicalSession
        Loaded canonical session timeline.
    include_preview : bool
        Whether short per-event labels should be included alongside structural counts.
    list_turns : bool
        Whether every turn should be listed with its number and the start of its prompt.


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
        turns=_list_turns(session) if list_turns else (),
    )


def _counts_to_report(counts: TransformationCounts) -> TransferCountsReport:
    return TransferCountsReport(
        user_messages=counts.user_messages,
        assistant_messages=counts.assistant_messages,
        tool_exchanges=counts.tool_exchanges,
        reasoning_summaries_inlined=counts.reasoning_summaries_inlined,
        opaque_signatures_stripped=counts.opaque_signatures_stripped,
        state_switches_preserved=counts.state_switches_preserved,
        subagent_runs_inlined=counts.subagent_runs_inlined,
        artifacts_materialized=counts.artifacts_materialized,
        memories_carried=counts.memories_carried,
        compactions_emitted=counts.compactions_emitted,
        interrupted_events_trimmed=counts.interrupted_events_trimmed,
        files_attached=counts.files_attached,
        files_as_text=counts.files_as_text,
        files_left_out=counts.files_left_out,
    )


def _verification_to_report(report: VerificationReport) -> VerificationSummaryReport:
    return VerificationSummaryReport(
        verified=report.verified,
        expected_user_turns=report.expected_user_turns,
        actual_user_turns=report.actual_user_turns,
        expected_assistant_turns=report.expected_assistant_turns,
        actual_assistant_turns=report.actual_assistant_turns,
        expected_tool_exchanges=report.expected_tool_exchanges,
        actual_tool_exchanges=report.actual_tool_exchanges,
        expected_rehitch_events=report.expected_rehitch_events,
        actual_rehitch_events=report.actual_rehitch_events,
        warnings=report.warnings,
    )


def git_hint_to_report(hint: GitContextHint | None) -> GitContextReport | None:

    """

    Translate an optional domain `GitContextHint` into its public `GitContextReport`.


    Parameters
    ----------
    hint : GitContextHint | None
        Sanitized repository hint from a bundle manifest or outcome.


    Returns
    -------
    report : GitContextReport | None
        Public git context report, or `None` when `hint` is `None`.


    Raises
    ------
    None.

    """

    if hint is None:
        return None
    return GitContextReport(
        remote_url=hint.remote_url,
        branch=hint.branch,
        head_commit=hint.head_commit,
        repo_name=hint.repo_name,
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
        counts=_counts_to_report(outcome.counts),
        verification=_verification_to_report(outcome.verification),
        earlier_copy=EarlierCopyReport(**outcome.earlier_copy.model_dump()) if outcome.earlier_copy is not None else None,
    )


def outcome_to_clean_report(outcome: CleanOutcome) -> CleanReport:

    """

    Translate the outcome of a cleanup into its public report.


    Parameters
    ----------
    outcome : CleanOutcome
        Files that go and files that stay.


    Returns
    -------
    report : CleanReport
        The same files as public models.


    Raises
    ------
    None.

    """

    return CleanReport(
        removable=tuple(StoredFileReport(**file.model_dump()) for file in outcome.removable),
        kept=tuple(StoredFileReport(**file.model_dump()) for file in outcome.kept),
        deleted=outcome.deleted,
        notes=outcome.notes,
    )


def manifest_to_inspect_report(bundle_path: str, manifest: BundleManifest) -> BundleInspectReport:

    """

    Translate a verified `BundleManifest` into its public `BundleInspectReport`.


    Parameters
    ----------
    bundle_path : str
        Path of the inspected `.rehitch` archive file.
    manifest : BundleManifest
        Validated manifest read from the archive.


    Returns
    -------
    BundleInspectReport
        Public inspection summary naming source metadata, git hints, and payload accounting.


    Raises
    ------
    None.

    """

    return BundleInspectReport(
        bundle_path=bundle_path,
        schema_version=manifest.schema_version,
        mode=manifest.mode,
        source_harness=manifest.source_harness,
        source_session_id=manifest.source_session_id,
        source_os=manifest.source_os,
        source_cwd=manifest.source_cwd,
        title=manifest.title,
        primary_model=manifest.primary_model,
        exported_at=manifest.exported_at,
        rehitch_version=manifest.rehitch_version,
        git=git_hint_to_report(manifest.git),
        includes_native=manifest.includes_native,
        includes_memories=manifest.includes_memories,
        includes_opaque_signatures=manifest.includes_opaque_signatures,
        entry_count=len(manifest.entries),
        total_payload_bytes=sum(entry.byte_size for entry in manifest.entries),
    )


def export_outcome_to_report(outcome: ExportOutcome) -> ExportReport:

    """

    Translate a domain `ExportOutcome` losslessly into its public `ExportReport`.


    Parameters
    ----------
    outcome : ExportOutcome
        Completed or dry-run bundle export result.


    Returns
    -------
    ExportReport
        Lossless public export summary carrying archive digest, counts, and git hints.


    Raises
    ------
    None.

    """

    return ExportReport(
        bundle_path=outcome.bundle_path,
        mode=outcome.mode,
        source_harness=outcome.source_harness,
        source_session_id=outcome.source_session_id,
        source_cwd=outcome.source_cwd,
        git=git_hint_to_report(outcome.git),
        includes_native=outcome.includes_native,
        includes_memories=outcome.includes_memories,
        includes_opaque_signatures=outcome.includes_opaque_signatures,
        entry_count=outcome.entry_count,
        byte_size=outcome.byte_size,
        bundle_sha256=outcome.bundle_sha256,
        dry_run=outcome.dry_run,
        estimated_tokens=outcome.estimated_tokens,
        counts=_counts_to_report(outcome.counts),
        secrets_found=dict(outcome.secrets_found),
        secrets_redacted=outcome.secrets_redacted,
        unclear_strings=outcome.unclear_strings,
    )


def import_outcome_to_report(outcome: ImportOutcome) -> ImportReport:

    """

    Translate a domain `ImportOutcome` losslessly into its public `ImportReport`.


    Parameters
    ----------
    outcome : ImportOutcome
        Completed or dry-run bundle import result.


    Returns
    -------
    ImportReport
        Lossless public import summary carrying applied mode, workspace mapping, counts, and verification.


    Raises
    ------
    None.

    """

    return ImportReport(
        bundle_path=outcome.bundle_path,
        applied_mode=outcome.applied_mode,
        source_harness=outcome.source_harness,
        source_session_id=outcome.source_session_id,
        source_os=outcome.source_os,
        source_cwd=outcome.source_cwd,
        target_harness=outcome.target_harness,
        target_session_id=outcome.target_session_id,
        target_path=outcome.target_path,
        sidecar_paths=outcome.sidecar_paths,
        archive_path=outcome.archive_path,
        effective_cwd=outcome.effective_cwd,
        cwd_remapped=outcome.cwd_remapped,
        git=git_hint_to_report(outcome.git),
        resume_command=outcome.resume_command,
        dry_run=outcome.dry_run,
        estimated_tokens=outcome.estimated_tokens,
        counts=_counts_to_report(outcome.counts),
        verification=_verification_to_report(outcome.verification),
    )
