from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from pathlib import Path

from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import (
    AmbiguousSessionError,
    SessionNotFoundError,
    VerificationFailedError,
)
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    InterruptedTurnEvent,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import (
    TransferOptions,
    TransferOutcome,
    TransformationCounts,
    VerificationReport,
)
from rehitch.services.formatting import extract_embedded_rehitch_items
from rehitch.services.normalization import fit_to_target_window, normalize_turn_boundary


def _utc_now_rfc3339() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _clean_user_texts(events: tuple[TimelineEvent, ...]) -> list[str]:
    texts: list[str] = []
    for ev in events:
        if isinstance(ev, UserMessageEvent):
            _, _, cleaned = extract_embedded_rehitch_items(ev.text)
            texts.append(cleaned)
    return texts


def _clean_assistant_texts(events: tuple[TimelineEvent, ...]) -> list[str]:
    texts: list[str] = []
    for ev in events:
        if isinstance(ev, AssistantMessageEvent):
            _, _, cleaned = extract_embedded_rehitch_items(ev.text)
            texts.append(cleaned)
    return texts


def _count_non_message_provenance(events: tuple[TimelineEvent, ...]) -> int:
    total = 0
    for ev in events:
        if isinstance(ev, ReasoningSummaryEvent) and bool(ev.summary_text):
            total += 1
        elif isinstance(
            ev,
            (
                StateSwitchEvent,
                SubagentRunEvent,
                ArtifactSnapshotEvent,
                MemorySnapshotEvent,
                InterruptedTurnEvent,
            ),
        ):
            total += 1
    return total


def _count_events(
    raw: CanonicalSession,
    fitted: CanonicalSession,
    trimmed_count: int,
) -> TransformationCounts:
    events = fitted.events
    return TransformationCounts(
        user_messages=sum(1 for ev in events if isinstance(ev, UserMessageEvent)),
        assistant_messages=sum(1 for ev in events if isinstance(ev, AssistantMessageEvent)),
        tool_exchanges=sum(1 for ev in events if isinstance(ev, ToolExchangeEvent)),
        reasoning_summaries_inlined=sum(
            1 for ev in events if isinstance(ev, ReasoningSummaryEvent) and bool(ev.summary_text)
        ),
        opaque_signatures_stripped=sum(
            1
            for ev in raw.events
            if isinstance(ev, ReasoningSummaryEvent) and ev.opaque_signature_omitted
        ),
        state_switches_preserved=sum(1 for ev in events if isinstance(ev, StateSwitchEvent)),
        subagent_runs_inlined=sum(1 for ev in events if isinstance(ev, SubagentRunEvent)),
        artifacts_materialized=sum(1 for ev in events if isinstance(ev, ArtifactSnapshotEvent)),
        memories_carried=sum(1 for ev in events if isinstance(ev, MemorySnapshotEvent)),
        compactions_emitted=sum(1 for ev in events if isinstance(ev, CompactionEvent)),
        interrupted_events_trimmed=trimmed_count,
    )


def verify_round_trip(
    expected: CanonicalSession,
    actual: CanonicalSession,
    target_harness: HarnessId,
) -> VerificationReport:

    """

    Verify structural and textual parity between the fitted timeline and written read-back.


    Parameters
    ----------
    expected : CanonicalSession
        Fitted canonical session passed into the target harness writer.
    actual : CanonicalSession
        Canonical session parsed immediately back from the written target artifact.
    target_harness : HarnessId
        Destination harness identifier evaluated for warnings and parity.


    Returns
    -------
    VerificationReport
        Detailed verification outcome recording expected versus observed counts and warnings.


    Raises
    ------
    None.

    """

    exp_users = _clean_user_texts(expected.events)
    act_users = _clean_user_texts(actual.events)
    exp_assistants = _clean_assistant_texts(expected.events)
    act_assistants = _clean_assistant_texts(actual.events)
    exp_tools = sum(1 for ev in expected.events if isinstance(ev, ToolExchangeEvent))
    act_tools = sum(1 for ev in actual.events if isinstance(ev, ToolExchangeEvent))
    exp_prov = _count_non_message_provenance(expected.events)
    act_prov = _count_non_message_provenance(actual.events)

    warnings: list[str] = []
    if exp_users != act_users:
        warnings.append(f"[{target_harness}] User message text sequence mismatch.")
    if exp_assistants != act_assistants:
        warnings.append(f"[{target_harness}] Assistant message text sequence mismatch.")
    if exp_tools != act_tools:
        warnings.append(f"[{target_harness}] Tool exchange count mismatch ({exp_tools} vs {act_tools}).")
    if exp_prov != act_prov:
        warnings.append(f"[{target_harness}] Provenance event count mismatch ({exp_prov} vs {act_prov}).")

    return VerificationReport(
        verified=not warnings,
        expected_user_turns=len(exp_users),
        actual_user_turns=len(act_users),
        expected_assistant_turns=len(exp_assistants),
        actual_assistant_turns=len(act_assistants),
        expected_tool_exchanges=exp_tools,
        actual_tool_exchanges=act_tools,
        expected_rehitch_events=exp_prov,
        actual_rehitch_events=act_prov,
        warnings=tuple(warnings),
    )


class TransferService:

    """

    Orchestrate source resolution, boundary trimming, window fitting, writing, and atomic rollback.


    Usage
    -----
    Wire with a mapping of `IHarnessAdapter` instances, a `RehitchConfig`, and
    a transaction journal factory, then invoke `transfer` with `TransferOptions`.
    ```python
    from rehitch.domain.schemas.transfers import TransferOptions
    from rehitch.services.transfer import TransferService

    service = TransferService(adapters=adapters, config=config, journal_factory=make_journal)
    outcome = service.transfer("11111111", None, TransferOptions(target_harness="codex"))
    ```

    """

    def __init__(
        self,
        adapters: Mapping[HarnessId, IHarnessAdapter],
        config: RehitchConfig,
        journal_factory: Callable[[], ITransactionJournal],
    ) -> None:

        """

        Initialize the transfer orchestrator with registered adapters, bounds, and journal factory.


        Parameters
        ----------
        adapters : Mapping[HarnessId, IHarnessAdapter]
            Adapter registry keyed by canonical harness identifier.
        config : RehitchConfig
            Runtime configuration providing defaults and size bounds.
        journal_factory : Callable[[], ITransactionJournal]
            Factory constructing one isolated transaction journal per transfer attempt.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._adapters = dict(adapters)
        self._config = config
        self._journal_factory = journal_factory

    def _match_descriptor_by_id(
        self,
        source_spec: str,
        descriptors: list[tuple[IHarnessAdapter, SessionDescriptor]],
    ) -> tuple[IHarnessAdapter, str]:
        if source_spec == "--latest":
            if not descriptors:
                raise SessionNotFoundError("No discoverable local sessions exist.")
            descriptors.sort(key=lambda pair: pair[1].updated_at or "", reverse=True)
            best_adapter, best_desc = descriptors[0]
            return best_adapter, best_desc.source_path

        exact = [pair for pair in descriptors if pair[1].session_id == source_spec]
        if len(exact) == 1:
            return exact[0][0], exact[0][1].source_path
        if len(exact) > 1:
            raise AmbiguousSessionError(
                f"Session identifier '{source_spec}' matched multiple harnesses.",
                [f"{pair[1].harness}:{pair[1].session_id}" for pair in exact],
            )
        if len(source_spec) >= 6:
            prefixed = [pair for pair in descriptors if pair[1].session_id.startswith(source_spec)]
            if len(prefixed) == 1:
                return prefixed[0][0], prefixed[0][1].source_path
            if len(prefixed) > 1:
                raise AmbiguousSessionError(
                    f"Session prefix '{source_spec}' matched multiple sessions.",
                    [f"{pair[1].harness}:{pair[1].session_id}" for pair in prefixed],
                )
        raise SessionNotFoundError(f"No session found matching '{source_spec}'.")

    def resolve_source(
        self,
        source_spec: str,
        source_harness: HarnessId | None = None,
        cwd_filter: str | None = None,
    ) -> tuple[IHarnessAdapter, str]:

        """

        Resolve a file path, exact session ID, unique ID prefix, or `--latest` selector.


        Parameters
        ----------
        source_spec : str
            Path on disk, exact session ID, minimum six-character ID prefix, or `--latest`.
        source_harness : HarnessId | None
            Optional source harness restriction narrowing session lookup.
        cwd_filter : str | None
            Optional working directory preference used when `--latest` is supplied.


        Returns
        -------
        resolved : tuple[IHarnessAdapter, str]
            Adapter owning the source session and its canonical path or identifier.


        Raises
        ------
        SessionNotFoundError
            When zero adapters recognize the provided local filesystem path.

        """

        candidates = self._candidate_adapters(source_harness)
        candidate_path = Path(source_spec)
        if source_spec != "--latest" and candidate_path.exists():
            for adapter in candidates:
                if adapter.owns_path(source_spec):
                    return adapter, str(candidate_path)
            raise SessionNotFoundError(f"No harness adapter recognizes source path: {source_spec}")

        descriptors = [
            (adapter, item)
            for adapter in candidates
            for item in adapter.list_sessions(cwd_filter=cwd_filter)
            if not item.is_subagent
        ]
        return self._match_descriptor_by_id(source_spec, descriptors)

    def _candidate_adapters(self, source_harness: HarnessId | None) -> list[IHarnessAdapter]:
        if source_harness is not None:
            adapter = self._adapters.get(source_harness)
            if adapter is None:
                raise SessionNotFoundError(f"Unsupported harness: {source_harness}")
            return [adapter]
        return list(self._adapters.values())

    def _dry_run_outcome(
        self,
        raw_session: CanonicalSession,
        fitted: CanonicalSession,
        target_adapter: IHarnessAdapter,
        origin: OriginStamp,
        archive_path: str | None,
        est_tokens: int,
        counts: TransformationCounts,
    ) -> TransferOutcome:
        dry_report = VerificationReport(
            verified=True,
            expected_user_turns=counts.user_messages,
            actual_user_turns=0,
            expected_assistant_turns=counts.assistant_messages,
            actual_assistant_turns=0,
            expected_tool_exchanges=counts.tool_exchanges,
            actual_tool_exchanges=0,
            expected_rehitch_events=_count_non_message_provenance(fitted.events),
            actual_rehitch_events=0,
        )
        return TransferOutcome(
            source_session_id=raw_session.session_id,
            source_harness=raw_session.source_harness,
            target_harness=target_adapter.harness_id(),
            target_session_id="dry-run",
            target_path="",
            archive_path=archive_path,
            resume_command=target_adapter.resume_command("<target-id>", origin.cwd),
            dry_run=True,
            estimated_tokens=est_tokens,
            counts=counts,
            verification=dry_report,
        )

    def transfer(
        self,
        source_spec: str,
        source_harness: HarnessId | None,
        options: TransferOptions,
    ) -> TransferOutcome:

        """

        Execute an end-to-end provenance-preserving session conversion with atomic verification.


        Parameters
        ----------
        source_spec : str
            Path on disk, exact session ID, prefix, or `--latest` selector.
        source_harness : HarnessId | None
            Optional source harness restriction.
        options : TransferOptions
            Target harness identifier and formatting, window, and rollback options.


        Returns
        -------
        TransferOutcome
            Complete transfer report, counts, verification result, and native resume command.


        Raises
        ------
        SessionNotFoundError
            When the target harness adapter is unregistered or source lookup fails.
        VerificationFailedError
            When read-back parity verification fails after transactional rollback completes.

        """

        target_adapter = self._adapters.get(options.target_harness)
        if target_adapter is None:
            raise SessionNotFoundError(f"Target harness not registered: {options.target_harness}")

        source_adapter, resolved_path = self.resolve_source(
            source_spec=source_spec,
            source_harness=source_harness,
            cwd_filter=options.cwd_override,
        )
        raw_session = source_adapter.read_session(resolved_path)
        bounded_session, trimmed_count = normalize_turn_boundary(
            raw_session, exclude_current_turn=options.exclude_current_turn
        )
        budget = (
            options.max_tokens
            if options.max_tokens is not None
            else target_adapter.default_token_budget()
        )
        journal = self._journal_factory()
        try:
            fitted, archive_path, est_tokens = fit_to_target_window(bounded_session, budget, journal)
            origin = OriginStamp(
                source_harness=raw_session.source_harness,
                source_session_id=raw_session.session_id,
                source_path=raw_session.source_path,
                primary_model=raw_session.primary_model,
                reasoning_effort=raw_session.reasoning_effort,
                cwd=options.cwd_override or raw_session.cwd,
                transferred_at=_utc_now_rfc3339(),
                prior_hops=raw_session.origin_chain,
            )
            counts = _count_events(raw_session, fitted, trimmed_count)
            if options.dry_run:
                outcome = self._dry_run_outcome(
                    raw_session,
                    fitted,
                    target_adapter,
                    origin,
                    archive_path,
                    est_tokens,
                    counts,
                )
                journal.rollback()
                return outcome

            written = target_adapter.write_session(fitted, origin, options, journal)
            re_read = target_adapter.read_session(written.primary_path)
            report = verify_round_trip(fitted, re_read, target_adapter.harness_id())
            if not report.verified:
                raise VerificationFailedError(
                    "Post-write read-back parity verification failed: "
                    + "; ".join(report.warnings)
                )
            journal.commit()
            return TransferOutcome(
                source_session_id=raw_session.session_id,
                source_harness=raw_session.source_harness,
                target_harness=written.target_harness,
                target_session_id=written.target_session_id,
                target_path=written.primary_path,
                sidecar_paths=written.sidecar_paths,
                archive_path=archive_path,
                resume_command=written.resume_command,
                dry_run=False,
                estimated_tokens=est_tokens,
                counts=counts,
                verification=report,
            )
        except Exception:
            journal.rollback()
            raise
