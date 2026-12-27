import json
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from rehitch.core.config import FILE_KINDS, RehitchConfig
from rehitch.domain.exceptions import (
    AmbiguousSessionError,
    CorruptSessionError,
    SessionNotFoundError,
    VerificationFailedError,
)
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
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
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import (
    TransferOptions,
    TransferOutcome,
    TransformationCounts,
    VerificationReport,
)
from rehitch.services.formatting import extract_embedded_rehitch_items
from rehitch.services.normalization import (
    carry_files,
    fit_to_target_window,
    normalize_turn_boundary,
    select_turns,
)

_PROVENANCE_KINDS = (
    "reasoning_summary",
    "state_switch",
    "subagent_run",
    "artifact_snapshot",
    "memory_snapshot",
    "interrupted_turn",
)
# Codex keeps its user's newest messages from before a compaction, and agy sends the prompts a checkpoint lists.
_KEPT_PROMPT_TOKENS: dict[HarnessId, int] = {"codex": 20_000, "antigravity": 10_000}
_OMIT_REASONING_BY_DEFAULT_TARGETS: frozenset[HarnessId] = frozenset({"claude"})


def _should_include_reasoning(target_harness: HarnessId, options: TransferOptions) -> bool:
    if options.include_reasoning is not None:
        return options.include_reasoning
    return target_harness not in _OMIT_REASONING_BY_DEFAULT_TARGETS


def _omit_reasoning_summaries(session: CanonicalSession) -> CanonicalSession:
    filtered = tuple(ev for ev in session.events if not isinstance(ev, ReasoningSummaryEvent))
    if len(filtered) == len(session.events):
        return session
    return session.model_copy(update={"events": filtered})


def _active_model(session: CanonicalSession) -> str | None:
    for ev in reversed(session.events):
        if isinstance(ev, StateSwitchEvent) and ev.switch_type == "model" and ev.new_value:
            return ev.new_value
        if isinstance(ev, AssistantMessageEvent) and ev.model:
            return ev.model
    return session.primary_model


def _resolve_target_budget(
    target_adapter: IHarnessAdapter,
    config: RehitchConfig,
    session: CanonicalSession,
    options: TransferOptions,
) -> int:
    if options.max_tokens is not None:
        return options.max_tokens
    adapter_default = target_adapter.default_token_budget()
    harness = target_adapter.harness_id()
    if adapter_default == config.budget_for(harness):
        return config.budget_for(harness, model=_active_model(session))
    return adapter_default


def _utc_now_rfc3339() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _timestamp_sort_key(descriptor: SessionDescriptor) -> tuple[float, str]:
    raw = descriptor.updated_at or descriptor.started_at or ""
    if raw:
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed.timestamp(), descriptor.session_id
        except ValueError:
            pass
    return -1.0, descriptor.session_id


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


def _provenance_counts_by_kind(events: tuple[TimelineEvent, ...]) -> dict[str, int]:
    counts: dict[str, int] = dict.fromkeys(_PROVENANCE_KINDS, 0)
    for ev in events:
        if isinstance(ev, ReasoningSummaryEvent):
            if ev.summary_text:
                counts["reasoning_summary"] += 1
        elif ev.kind in counts:
            counts[ev.kind] += 1
    return counts


def _count_non_message_provenance(events: tuple[TimelineEvent, ...]) -> int:
    return sum(_provenance_counts_by_kind(events).values())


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


def fingerprint_session(session: CanonicalSession) -> str:

    """

    Condense what a session says into one value, so a later reading can tell whether it changed.


    Parameters
    ----------
    session : CanonicalSession
        Session as its harness's adapter read it.


    Returns
    -------
    fingerprint : str
        SHA-256 over the workspace and every event but the memories, which all sessions of a workspace share. The
        title is left out, because a harness changes it by itself.


    Raises
    ------
    None.

    """

    digest = sha256(json.dumps(session.cwd).encode("utf-8"))
    for event in session.events:
        if not isinstance(event, MemorySnapshotEvent):
            digest.update(event.model_dump_json(exclude={"provenance"}).encode("utf-8") + b"\n")
    return digest.hexdigest()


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
    exp_by_kind = _provenance_counts_by_kind(expected.events)
    act_by_kind = _provenance_counts_by_kind(actual.events)
    exp_prov = sum(exp_by_kind.values())
    act_prov = sum(act_by_kind.values())
    exp_compactions = sum(1 for ev in expected.events if isinstance(ev, CompactionEvent))
    act_compactions = sum(1 for ev in actual.events if isinstance(ev, CompactionEvent))

    warnings: list[str] = []
    if exp_users != act_users:
        warnings.append(
            f"[{target_harness}] User message text sequence mismatch ({len(exp_users)} vs {len(act_users)})."
        )
    if exp_assistants != act_assistants:
        warnings.append(
            f"[{target_harness}] Assistant message text sequence mismatch ({len(exp_assistants)} vs {len(act_assistants)})."
        )
    if exp_tools != act_tools:
        warnings.append(f"[{target_harness}] Tool exchange count mismatch ({exp_tools} vs {act_tools}).")
    if exp_by_kind != act_by_kind:
        diffs = ", ".join(
            f"{k}: {exp_by_kind[k]} vs {act_by_kind[k]}"
            for k in _PROVENANCE_KINDS
            if exp_by_kind[k] != act_by_kind[k]
        )
        warnings.append(
            f"[{target_harness}] Provenance event count mismatch ({exp_prov} vs {act_prov}; {diffs})."
        )
    if exp_compactions != act_compactions:
        warnings.append(
            f"[{target_harness}] Compaction event count mismatch ({exp_compactions} vs {act_compactions})."
        )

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
        all_descriptors: list[tuple[IHarnessAdapter, SessionDescriptor]],
    ) -> tuple[IHarnessAdapter, str]:
        if source_spec == "--latest":
            if not descriptors:
                raise SessionNotFoundError("No discoverable local sessions exist.")
            descriptors.sort(key=lambda pair: _timestamp_sort_key(pair[1]), reverse=True)
            best_adapter, best_desc = descriptors[0]
            return best_adapter, best_desc.source_path

        exact = [pair for pair in descriptors if pair[1].session_id == source_spec]
        if not exact:
            exact = [pair for pair in all_descriptors if pair[1].session_id == source_spec]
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

    def _resolve_existing_file(
        self,
        source_spec: str,
        candidates: list[IHarnessAdapter],
    ) -> tuple[IHarnessAdapter, str]:
        for adapter in candidates:
            if adapter.owns_path(source_spec):
                return adapter, source_spec
        for adapter in candidates:
            try:
                adapter.read_session(source_spec)
                return adapter, source_spec
            except (CorruptSessionError, SessionNotFoundError):
                continue
        raise SessionNotFoundError(f"No harness adapter recognizes source path: {source_spec}")

    def resolve_source(
        self,
        source_spec: str,
        source_harness: HarnessId | None = None,
        cwd_filter: str | None = None,
    ) -> tuple[IHarnessAdapter, str]:

        """

        Resolve a file path, DB locator, exact session ID, unique ID prefix, or `--latest` selector.


        Parameters
        ----------
        source_spec : str
            Path on disk, DB locator (`opencode.db#<id>`), exact session ID, minimum six-character ID prefix, or `--latest`.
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
            When `source_spec` is empty or zero adapters recognize the local path or identifier.

        """

        if not source_spec or not source_spec.strip():
            raise SessionNotFoundError("Session source specification cannot be empty.")

        candidates = self._candidate_adapters(source_harness)
        if source_spec != "--latest":
            for adapter in candidates:
                if adapter.owns_path(source_spec):
                    return adapter, source_spec
            candidate_path = Path(source_spec)
            if candidate_path.is_file():
                return self._resolve_existing_file(source_spec, candidates)

        effective_cwd_filter = cwd_filter if source_spec == "--latest" else None
        all_descriptors = [
            (adapter, item)
            for adapter in candidates
            for item in adapter.list_sessions(cwd_filter=effective_cwd_filter)
        ]
        top_level = [(adapter, item) for adapter, item in all_descriptors if not item.is_subagent]
        return self._match_descriptor_by_id(source_spec, top_level, all_descriptors)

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
        effective_cwd: str | None,
        options: TransferOptions,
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
        resume_hint = options.output_bundle_path or effective_cwd
        return TransferOutcome(
            source_session_id=raw_session.session_id,
            source_harness=raw_session.source_harness,
            target_harness=target_adapter.harness_id(),
            target_session_id="dry-run",
            target_path="",
            archive_path=None,
            effective_cwd=effective_cwd,
            resume_command=target_adapter.resume_command("<target-id>", resume_hint),
            dry_run=True,
            estimated_tokens=est_tokens,
            counts=counts,
            verification=dry_report,
        )

    def transfer_loaded_session(
        self,
        raw_session: CanonicalSession,
        options: TransferOptions,
    ) -> TransferOutcome:

        """

        Execute the canonical transfer pipeline on an already loaded `CanonicalSession`.


        Parameters
        ----------
        raw_session : CanonicalSession
            Loaded canonical session from a local harness store or portable bundle.
        options : TransferOptions
            Target harness identifier and formatting, window, and rollback options.


        Returns
        -------
        TransferOutcome
            Complete transfer report, counts, verification result, and native resume command.


        Raises
        ------
        SessionNotFoundError
            When the target harness adapter is unregistered.
        VerificationFailedError
            When read-back parity verification fails after transactional rollback completes.

        """

        target_adapter = self._adapters.get(options.target_harness)
        if target_adapter is None:
            raise SessionNotFoundError(f"Target harness not registered: {options.target_harness}")

        if options.turns is not None:
            raw_session = select_turns(raw_session, options.turns)
        bounded_session, trimmed_count = normalize_turn_boundary(
            raw_session, exclude_current_turn=options.exclude_current_turn
        )
        prepared_session = (
            bounded_session
            if _should_include_reasoning(target_adapter.harness_id(), options)
            else _omit_reasoning_summaries(bounded_session)
        )
        # A move within one harness keeps every file, unless this move says otherwise.
        within_one = raw_session.source_harness == target_adapter.harness_id()
        kinds = options.files if options.files is not None else FILE_KINDS if within_one else self._config.files
        prepared_session, files = carry_files(prepared_session, target_adapter.harness_id(), kinds)
        budget = _resolve_target_budget(target_adapter, self._config, prepared_session, options)
        effective_cwd = options.cwd_override or raw_session.cwd
        journal = self._journal_factory()
        try:
            fitted, archive_path, est_tokens = fit_to_target_window(
                prepared_session,
                budget,
                journal,
                kept_prompt_tokens=_KEPT_PROMPT_TOKENS.get(target_adapter.harness_id(), 0),
            )
            origin = OriginStamp(
                source_harness=raw_session.source_harness,
                source_session_id=raw_session.session_id,
                source_path=raw_session.source_path,
                primary_model=raw_session.primary_model,
                reasoning_effort=raw_session.reasoning_effort,
                cwd=raw_session.cwd,
                transferred_at=_utc_now_rfc3339(),
                prior_hops=raw_session.origin_chain,
            )
            counts = _count_events(raw_session, fitted, trimmed_count).model_copy(
                update={
                    "files_attached": files.attached,
                    "files_as_text": files.as_text,
                    "files_left_out": files.left_out,
                }
            )
            if options.dry_run:
                outcome = self._dry_run_outcome(
                    raw_session,
                    fitted,
                    target_adapter,
                    effective_cwd,
                    options,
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
                effective_cwd=effective_cwd,
                resume_command=written.resume_command,
                dry_run=False,
                estimated_tokens=est_tokens,
                counts=counts,
                verification=report,
                fingerprint=fingerprint_session(re_read),
            )
        except BaseException:
            journal.rollback()
            raise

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
            Path on disk, DB locator, exact session ID, prefix, or `--latest` selector.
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

        """

        if options.target_harness not in self._adapters:
            raise SessionNotFoundError(f"Target harness not registered: {options.target_harness}")

        source_adapter, resolved_path = self.resolve_source(
            source_spec=source_spec,
            source_harness=source_harness,
            cwd_filter=options.cwd_override if source_spec == "--latest" else None,
        )
        raw_session = source_adapter.read_session(resolved_path)
        return self.transfer_loaded_session(raw_session, options)
