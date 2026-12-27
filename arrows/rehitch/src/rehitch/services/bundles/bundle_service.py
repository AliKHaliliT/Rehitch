from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal, NamedTuple

from rehitch.core.config import RehitchConfig
from rehitch.core.paths import is_absolute_path, names_network_path
from rehitch.core.version import VERSION
from rehitch.domain.exceptions import (
    CorruptSessionError,
    RehitchError,
    SessionNotFoundError,
    TargetConflictError,
    VerificationFailedError,
    WorkspaceResolutionError,
)
from rehitch.domain.interfaces import (
    IBundleArchiveStore,
    IHarnessAdapter,
    INativeSessionPacker,
    ITransactionJournal,
    IWorkspaceResolver,
)
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.bundles import (
    CANONICAL_ENTRY_NAME,
    BundleEntryDigest,
    BundleManifest,
    BundleMode,
    ExportOptions,
    ExportOutcome,
    GitContextHint,
    ImportOptions,
    ImportOutcome,
    NativeSessionPackage,
    serialize_canonical_session,
)
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    MediaAttachment,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.transfers import (
    TransferOptions,
    TransformationCounts,
    VerificationReport,
)
from rehitch.services.bundles.session_ids import choose_target_session_id, rename_session_ids
from rehitch.services.formatting import extract_embedded_rehitch_items
from rehitch.services.normalization import (
    estimate_event_tokens,
    estimate_text_tokens,
    normalize_turn_boundary,
    select_turns,
)
from rehitch.services.redaction import SecretFinder, SecretReport, session_texts
from rehitch.services.trajectories import build_atif_document, name_atif_file, pack_atif_file
from rehitch.services.transcripts import name_transcript_file, write_transcript
from rehitch.services.transfer import TransferService


def _utc_now_rfc3339() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _attached_files(event: TimelineEvent) -> tuple[MediaAttachment, ...]:
    if isinstance(event, UserMessageEvent):
        return event.attachments
    return event.output_attachments if isinstance(event, ToolExchangeEvent) else ()


class _Document(NamedTuple):
    mode: Literal["markdown", "atif"]
    path: str
    data: bytes
    entry_count: int
    estimated_tokens: int
    files: dict[str, int]


def _build_trajectory(session: CanonicalSession, options: ExportOptions) -> _Document:
    attached = [file for event in session.events for file in _attached_files(event)]
    path = name_atif_file(options.output_path, holds_files=bool(attached))
    with_files = path.lower().endswith(".tar.zst")
    document = build_atif_document(session, datetime.now(UTC), with_files=with_files)
    return _Document(
        mode="atif",
        path=path,
        data=pack_atif_file(path, document),
        entry_count=len(document.records),
        estimated_tokens=sum(estimate_event_tokens(event) for event in session.events),
        files={"files_attached" if with_files else "files_left_out": len(attached)},
    )


def _build_transcript(session: CanonicalSession, options: ExportOptions) -> _Document:
    first_turn = options.turns.first if options.turns is not None else 1
    transcript = write_transcript(session, first_turn=first_turn, shorten=options.shorten)
    return _Document(
        mode="markdown",
        path=name_transcript_file(options.output_path),
        data=transcript.text.encode("utf-8"),
        entry_count=1,
        estimated_tokens=estimate_text_tokens(transcript.text),
        files={"files_as_text": transcript.files_as_text, "files_left_out": transcript.files_left_out},
    )


def _choose_events(raw: CanonicalSession, options: ExportOptions) -> tuple[CanonicalSession, int, ExportOptions]:
    session, trimmed_count = raw, 0
    if options.turns is not None:
        # A transcript has a place of its own for the note, outside of what the user said.
        session = select_turns(session, options.turns, leave_note=options.format != "markdown")
        # The original files hold every turn.
        options = options.model_copy(update={"include_native": False})
    if options.exclude_current_turn:
        session, trimmed_count = normalize_turn_boundary(session, exclude_current_turn=True)
    if not options.include_memories:
        session = _strip_memories(session)
        if _holds_transferred_memories(raw):
            # The raw transcript would still show them.
            options = options.model_copy(update={"include_native": False})
    return session, trimmed_count, options


def _strip_memories(session: CanonicalSession) -> CanonicalSession:
    filtered = tuple(ev for ev in session.events if not isinstance(ev, MemorySnapshotEvent))
    if len(filtered) == len(session.events):
        return session
    return session.model_copy(update={"events": filtered})


def _holds_transferred_memories(session: CanonicalSession) -> bool:
    # A memory read from the harness's own files names this session, and one that a transfer put into it names another.
    return any(
        isinstance(ev, MemorySnapshotEvent) and ev.provenance.source_session_id != session.session_id
        for ev in session.events
    )


def _clean_texts(events: tuple[TimelineEvent, ...], *, is_user: bool) -> list[str]:
    texts: list[str] = []
    target_cls = UserMessageEvent if is_user else AssistantMessageEvent
    for ev in events:
        if isinstance(ev, target_cls):
            _, _, cleaned = extract_embedded_rehitch_items(ev.text)
            texts.append(cleaned)
    return texts


def _describe_runs(events: tuple[TimelineEvent, ...], renamed: Mapping[str, str]) -> list[tuple[object, ...]]:
    # A preview of a step is cut off, so an ID at its end cannot be told from another. The tool and its outcome can.
    return sorted(
        (
            rename_session_ids(ev.prompt, renamed),
            ev.status,
            rename_session_ids(ev.final_output, renamed),
            tuple((step.tool_name, step.is_error) for step in ev.tool_steps),
        )
        for ev in events
        if isinstance(ev, SubagentRunEvent)
    )


def _count_session_events(
    raw: CanonicalSession,
    prepared: CanonicalSession,
    trimmed_count: int,
) -> TransformationCounts:
    events = prepared.events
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


def _merge_git_hint(
    detected: GitContextHint | None,
    session_branch: str | None,
) -> GitContextHint | None:
    if detected is not None:
        if detected.branch or not session_branch:
            return detected
        return detected.model_copy(update={"branch": session_branch})
    if session_branch:
        return GitContextHint(branch=session_branch)
    return None


def _build_manifest_entries(
    canonical_bytes: bytes,
    native_package: NativeSessionPackage | None,
) -> tuple[BundleEntryDigest, ...]:
    entries: list[BundleEntryDigest] = [
        BundleEntryDigest(
            arcname=CANONICAL_ENTRY_NAME,
            sha256=sha256(canonical_bytes).hexdigest(),
            byte_size=len(canonical_bytes),
            role="canonical",
        )
    ]
    if native_package is not None:
        entries.extend(
            BundleEntryDigest(
                arcname=item.arcname,
                sha256=sha256(item.data).hexdigest(),
                byte_size=len(item.data),
                role=item.role,
                sidecar_kind=item.sidecar_kind,
                relpath=item.relpath,
            )
            for item in sorted(native_package.files, key=lambda f: f.arcname)
        )
    return tuple(entries)


def _unbound_workspace_message(manifest: BundleManifest, *, is_network: bool) -> str:
    label = f"Source workspace '{manifest.source_cwd or '(unset)'}' (from {manifest.source_os})"
    parts = [
        f"{label} is a network path, and opening it would offer your credentials to its host, "
        "so this import did not check whether it exists."
        if is_network
        else f"{label} does not exist on this machine."
    ]
    if manifest.git and manifest.git.remote_url:
        branch_note = f" (branch '{manifest.git.branch}')" if manifest.git.branch else ""
        parts.append(f"Git remote hint: {manifest.git.remote_url}{branch_note}.")
    rerun = "Re-run with --cwd <local-folder> (or --cwd . / --create-cwd) to bind this machine's workspace"
    parts.append(f"{rerun}, or pass that path to --cwd yourself if you trust its host." if is_network else f"{rerun}.")
    return " ".join(parts)


def _missing_override_workspace_message(override_path: str) -> str:
    return (
        f"Target workspace '{override_path}' passed via --cwd does not exist on this machine. "
        "Create the directory first or re-run with --create-cwd."
    )


def _refuse_denied_memories(session: CanonicalSession, package: NativeSessionPackage | None) -> None:
    has_file = package is not None and any(item.sidecar_kind == "memory" for item in package.files)
    if has_file or any(isinstance(ev, MemorySnapshotEvent) for ev in session.events):
        raise CorruptSessionError(
            "The manifest of this bundle says it holds no memories, but it carries some, so it is damaged or forged."
        )


def _refuse_unkeepable_id(adapter: IHarnessAdapter, session_id: str) -> None:
    harness = adapter.harness_id()
    kept_id = choose_target_session_id(harness, session_id, preserve=True)
    # A disk that ignores case, the default on Windows and macOS, finds one session's files under the other's name.
    if any(stored.session_id.lower() == kept_id.lower() for stored in adapter.list_sessions()):
        raise TargetConflictError(
            f"Session '{kept_id}' already exists in {harness}; re-run without --preserve-id to import a copy."
        )


def verify_native_round_trip(
    expected: CanonicalSession,
    actual: CanonicalSession,
    target_harness: HarnessId,
    target_session_id: str,
    effective_cwd: str,
    workspace_resolver: IWorkspaceResolver,
    renamed_ids: Mapping[str, str] | None = None,
) -> VerificationReport:

    """

    Verify core conversational parity, session identity, and remapped workspace after bare native import.


    Parameters
    ----------
    expected : CanonicalSession
        Canonical session snapshot recorded inside the portable bundle.
    actual : CanonicalSession
        Canonical session read back immediately from the newly unpacked native files.
    target_harness : HarnessId
        Destination harness identifier matching the unpacked native format.
    target_session_id : str
        ID the import reports for the session it wrote.
    effective_cwd : str
        Local workspace path bound during import.
    workspace_resolver : IWorkspaceResolver
        Port comparing normalized workspace paths across OS conventions.
    renamed_ids : Mapping[str, str] | None
        New ID by old ID where the import renamed a session together with its child sessions. Their runs are
        then compared one by one as well.


    Returns
    -------
    VerificationReport
        Parity verification outcome reporting any structural, identity, or workspace mismatch.


    Raises
    ------
    None.

    """

    renamed = renamed_ids or {}
    exp_users = [rename_session_ids(text, renamed) for text in _clean_texts(expected.events, is_user=True)]
    act_users = _clean_texts(actual.events, is_user=True)
    exp_assistants = [rename_session_ids(text, renamed) for text in _clean_texts(expected.events, is_user=False)]
    act_assistants = _clean_texts(actual.events, is_user=False)
    exp_tools = sum(1 for ev in expected.events if isinstance(ev, ToolExchangeEvent))
    act_tools = sum(1 for ev in actual.events if isinstance(ev, ToolExchangeEvent))
    exp_compactions = sum(1 for ev in expected.events if isinstance(ev, CompactionEvent))
    act_compactions = sum(1 for ev in actual.events if isinstance(ev, CompactionEvent))
    exp_subagents = sum(1 for ev in expected.events if isinstance(ev, SubagentRunEvent))
    act_subagents = sum(1 for ev in actual.events if isinstance(ev, SubagentRunEvent))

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
    if exp_compactions != act_compactions:
        warnings.append(
            f"[{target_harness}] Compaction event count mismatch ({exp_compactions} vs {act_compactions})."
        )
    if exp_subagents != act_subagents:
        warnings.append(
            f"[{target_harness}] Subagent run count mismatch ({exp_subagents} vs {act_subagents})."
        )
    elif renamed and _describe_runs(expected.events, renamed) != _describe_runs(actual.events, {}):
        warnings.append(f"[{target_harness}] A subagent run reads back with another prompt, status, step, or answer.")
    if actual.session_id != target_session_id:
        warnings.append(
            f"[{target_harness}] Session ID mismatch after native import ({actual.session_id!r} vs {target_session_id!r})."
        )
    if actual.cwd and not workspace_resolver.paths_match(actual.cwd, effective_cwd):
        warnings.append(
            f"[{target_harness}] Workspace CWD mismatch after native import ('{actual.cwd}' vs '{effective_cwd}')."
        )

    return VerificationReport(
        verified=not warnings,
        expected_user_turns=len(exp_users),
        actual_user_turns=len(act_users),
        expected_assistant_turns=len(exp_assistants),
        actual_assistant_turns=len(act_assistants),
        expected_tool_exchanges=exp_tools,
        actual_tool_exchanges=act_tools,
        expected_rehitch_events=exp_subagents,
        actual_rehitch_events=act_subagents,
        warnings=tuple(warnings),
    )


class BundleService:

    """

    Orchestrate portable cross-machine `.rehitch` bundle export, inspection, and import.


    Usage
    -----
    Wire with registered adapters, `TransferService`, `IBundleArchiveStore`, native
    packers, `IWorkspaceResolver`, and a journal factory, then call `export_session`,
    `inspect_bundle`, or `import_bundle`.
    ```python
    from rehitch.domain.schemas.bundles import ExportOptions
    from rehitch.services.bundles import BundleService

    service = BundleService(
        adapters=adapters,
        transfer_service=transfer_service,
        bundle_store=bundle_store,
        native_packers=packers,
        workspace_resolver=resolver,
        config=config,
        journal_factory=make_journal,
    )
    outcome = service.export_session("11111111", None, ExportOptions(output_path="out.rehitch"))
    ```

    """

    def __init__(
        self,
        *,
        adapters: Mapping[HarnessId, IHarnessAdapter],
        transfer_service: TransferService,
        bundle_store: IBundleArchiveStore,
        native_packers: Mapping[HarnessId, INativeSessionPacker],
        workspace_resolver: IWorkspaceResolver,
        config: RehitchConfig,
        journal_factory: Callable[[], ITransactionJournal],
        rehitch_version: str = VERSION,
    ) -> None:

        """

        Bind bundle storage, native packers, workspace inspection, and transfer services.


        Parameters
        ----------
        adapters : Mapping[HarnessId, IHarnessAdapter]
            Registered harness adapters keyed by canonical identifier.
        transfer_service : TransferService
            Canonical transfer orchestrator reused for cross-harness bundle imports.
        bundle_store : IBundleArchiveStore
            Archive codec writing and verifying `.rehitch` bundles.
        native_packers : Mapping[HarnessId, INativeSessionPacker]
            Per-harness native file packers supporting bare same-harness moves.
        workspace_resolver : IWorkspaceResolver
            Workspace path and git context inspector.
        config : RehitchConfig
            Runtime file and record size bounds.
        journal_factory : Callable[[], ITransactionJournal]
            Factory returning one isolated transaction journal per operation.
        rehitch_version : str
            Package version string stamped into exported bundle manifests.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._adapters = dict(adapters)
        self._transfer_service = transfer_service
        self._bundle_store = bundle_store
        self._native_packers = dict(native_packers)
        self._workspace_resolver = workspace_resolver
        self._config = config
        self._journal_factory = journal_factory
        self._rehitch_version = rehitch_version

    def inspect_bundle(self, bundle_path: str) -> BundleManifest:

        """

        Read and validate the manifest of a portable `.rehitch` archive without modifying disk.


        Parameters
        ----------
        bundle_path : str
            Path to an existing `.rehitch` archive file.


        Returns
        -------
        BundleManifest
            Validated bundle metadata, entry digests, and sanitized git hints.


        Raises
        ------
        None.

        """

        return self._bundle_store.read_manifest(bundle_path)

    def _select_native_package(
        self,
        resolved_path: str,
        working_session: CanonicalSession,
        options: ExportOptions,
        trimmed_count: int,
    ) -> NativeSessionPackage | None:
        if not options.include_native or trimmed_count > 0:
            return None
        packer = self._native_packers.get(working_session.source_harness)
        if packer is None:
            return None
        return packer.pack_native(
            resolved_path,
            working_session,
            include_memories=options.include_memories,
        )

    def _build_finder(self, cwd: str | None) -> SecretFinder:
        try:
            return SecretFinder(self._workspace_resolver.read_env_values(cwd), self._config.redact)
        except ValueError as exc:
            raise RehitchError(str(exc)) from exc

    def _export_document(
        self,
        session: CanonicalSession,
        options: ExportOptions,
        counts: TransformationCounts,
        secrets: SecretReport,
    ) -> ExportOutcome:
        document = _build_transcript(session, options) if options.format == "markdown" else _build_trajectory(session, options)
        if options.dry_run and not options.overwrite:
            self._bundle_store.refuse_taken_path(document.path)
        if not options.dry_run:
            journal = self._journal_factory()
            try:
                write = journal.replace_bytes_with_backup if options.overwrite else journal.write_bytes_exclusive
                write(document.path, document.data)
                journal.commit()
            except BaseException:
                journal.rollback()
                raise
        return ExportOutcome(
            bundle_path=document.path,
            mode=document.mode,
            source_harness=session.source_harness,
            source_session_id=session.session_id,
            source_cwd=session.cwd,
            includes_native=False,
            includes_memories=options.include_memories,
            includes_opaque_signatures=False,
            entry_count=document.entry_count,
            byte_size=len(document.data),
            bundle_sha256="dry-run" if options.dry_run else sha256(document.data).hexdigest(),
            dry_run=options.dry_run,
            estimated_tokens=document.estimated_tokens,
            counts=counts.model_copy(update=document.files),
            secrets_found=secrets.found,
            secrets_redacted=options.redact,
            unclear_strings=secrets.unclear,
        )

    def export_session(
        self,
        source_spec: str,
        source_harness: HarnessId | None,
        options: ExportOptions,
        *,
        cwd_filter: str | None = None,
    ) -> ExportOutcome:

        """

        Package one local session into a self-contained portable `.rehitch` archive.


        Parameters
        ----------
        source_spec : str
            Path on disk, DB locator, exact session ID, minimum six-character prefix, or `--latest`.
        source_harness : HarnessId | None
            Optional source harness restriction.
        options : ExportOptions
            Output file path, hybrid versus canonical mode, memory inclusion, and dry-run flags.
        cwd_filter : str | None
            Optional working directory preference when `source_spec` is `--latest`.


        Returns
        -------
        ExportOutcome
            Summary of exported entries, integrity hash, mode, git hints, and event counts.


        Raises
        ------
        SessionNotFoundError
            When no matching local session exists.
        TargetConflictError
            When `options.output_path` already exists and `options.overwrite` is `False`.

        """

        source_adapter, resolved_path = self._transfer_service.resolve_source(
            source_spec=source_spec,
            source_harness=source_harness,
            cwd_filter=cwd_filter if source_spec == "--latest" else None,
        )
        raw_session = source_adapter.read_session(resolved_path)
        working_session, trimmed_count, options = _choose_events(raw_session, options)
        finder = self._build_finder(working_session.cwd)
        if options.redact or options.format != "rehitch":
            # The original files hold records Rehitch does not read, so only the neutral copy can be cleaned for certain.
            options = options.model_copy(update={"include_native": False})
        native_pkg = self._select_native_package(resolved_path, working_session, options, trimmed_count)
        texts = session_texts(working_session)
        texts += [item.data.decode("utf-8", "ignore") for item in (native_pkg.files if native_pkg is not None else ())]
        secrets = finder.search(texts)
        if options.redact:
            working_session = finder.redact_session(working_session)
        if options.format != "rehitch":
            counts = _count_session_events(raw_session, working_session, trimmed_count)
            return self._export_document(working_session, options, counts, secrets)
        mode: BundleMode = "hybrid" if native_pkg is not None else "canonical"
        has_opaque_sigs = any(
            isinstance(ev, ReasoningSummaryEvent) and ev.opaque_signature_omitted
            for ev in raw_session.events
        )
        includes_opaque = native_pkg is not None and (has_opaque_sigs or native_pkg.children_hold_signatures)
        git_hint = _merge_git_hint(
            self._workspace_resolver.detect_git_context(working_session.cwd),
            working_session.git_branch,
        )
        canonical_bytes = serialize_canonical_session(working_session)
        entries = _build_manifest_entries(canonical_bytes, native_pkg)
        manifest = BundleManifest(
            mode=mode,
            source_harness=working_session.source_harness,
            source_session_id=working_session.session_id,
            source_os=self._workspace_resolver.current_os(),
            source_cwd=working_session.cwd,
            title=working_session.title,
            primary_model=working_session.primary_model,
            exported_at=_utc_now_rfc3339(),
            rehitch_version=self._rehitch_version,
            git=git_hint,
            includes_native=native_pkg is not None,
            includes_memories=options.include_memories,
            includes_opaque_signatures=includes_opaque,
            entries=entries,
        )
        counts = _count_session_events(raw_session, working_session, trimmed_count)
        est_tokens = sum(estimate_event_tokens(ev) for ev in working_session.events)
        if options.dry_run:
            if not options.overwrite:
                self._bundle_store.refuse_taken_path(options.output_path)
            archive = self._bundle_store.pack_bundle(manifest, working_session, native_pkg)
            return ExportOutcome(
                bundle_path=options.output_path,
                mode=mode,
                source_harness=manifest.source_harness,
                source_session_id=manifest.source_session_id,
                source_cwd=manifest.source_cwd,
                git=git_hint,
                includes_native=manifest.includes_native,
                includes_memories=manifest.includes_memories,
                includes_opaque_signatures=manifest.includes_opaque_signatures,
                entry_count=len(entries),
                byte_size=len(archive),
                bundle_sha256="dry-run",
                dry_run=True,
                estimated_tokens=est_tokens,
                counts=counts,
                secrets_found=secrets.found,
                secrets_redacted=options.redact,
                unclear_strings=secrets.unclear,
            )

        journal = self._journal_factory()
        try:
            byte_size, digest = self._bundle_store.write_bundle(
                options.output_path,
                manifest,
                working_session,
                native_pkg,
                journal,
                overwrite=options.overwrite,
            )
            journal.commit()
        except BaseException:
            journal.rollback()
            raise

        return ExportOutcome(
            bundle_path=options.output_path,
            mode=mode,
            source_harness=manifest.source_harness,
            source_session_id=manifest.source_session_id,
            source_cwd=manifest.source_cwd,
            git=git_hint,
            includes_native=manifest.includes_native,
            includes_memories=manifest.includes_memories,
            includes_opaque_signatures=manifest.includes_opaque_signatures,
            entry_count=len(entries),
            byte_size=byte_size,
            bundle_sha256=digest,
            dry_run=False,
            estimated_tokens=est_tokens,
            counts=counts,
            secrets_found=secrets.found,
            secrets_redacted=options.redact,
            unclear_strings=secrets.unclear,
        )

    def _resolve_import_workspace(
        self,
        manifest: BundleManifest,
        options: ImportOptions,
    ) -> tuple[str, bool]:
        if options.cwd_override is not None and options.cwd_override.strip():
            raw_override = options.cwd_override.strip()
            exists = self._workspace_resolver.directory_exists(raw_override)
            if not exists and not options.create_cwd:
                raise WorkspaceResolutionError(
                    _missing_override_workspace_message(raw_override),
                    source_cwd=manifest.source_cwd,
                    source_os=manifest.source_os,
                    git_remote=manifest.git.remote_url if manifest.git else None,
                    git_branch=manifest.git.branch if manifest.git else None,
                )
            if not exists and options.create_cwd and not options.dry_run:
                effective = self._workspace_resolver.ensure_directory(raw_override)
            else:
                effective = self._workspace_resolver.normalize_path(raw_override)
            remapped = not self._workspace_resolver.paths_match(effective, manifest.source_cwd)
            return effective, remapped

        source_cwd, os_id = manifest.source_cwd or "", self._workspace_resolver.current_os()
        is_network = names_network_path(source_cwd, os_id)
        if (
            is_absolute_path(source_cwd, os_id)
            and not is_network
            and self._workspace_resolver.directory_exists(source_cwd)
        ):
            return self._workspace_resolver.normalize_path(source_cwd), False

        raise WorkspaceResolutionError(
            _unbound_workspace_message(manifest, is_network=is_network),
            source_cwd=manifest.source_cwd,
            source_os=manifest.source_os,
            git_remote=manifest.git.remote_url if manifest.git else None,
            git_branch=manifest.git.branch if manifest.git else None,
        )

    def _resolve_import_mode(
        self,
        manifest: BundleManifest,
        target_harness: HarnessId,
        native_pkg: NativeSessionPackage | None,
        options: ImportOptions,
    ) -> Literal["native", "canonical"]:
        same_harness = target_harness == manifest.source_harness
        packer_available = native_pkg is not None and target_harness in self._native_packers
        if options.mode == "native":
            if not same_harness:
                raise RehitchError(
                    f"Native bare import requires target harness '{manifest.source_harness}' "
                    f"to match bundle source; got '{target_harness}'. Use --mode canonical instead."
                )
            if not packer_available:
                raise RehitchError(
                    "Bundle does not carry raw native files for bare import; re-run with --mode canonical."
                )
            return "native"
        if options.mode == "canonical":
            return "canonical"
        forces_canonical = any(
            choice is not None for choice in (options.max_tokens, options.include_reasoning, options.files)
        )
        if same_harness and packer_available and not forces_canonical:
            return "native"
        return "canonical"

    def _import_native(
        self,
        manifest: BundleManifest,
        canonical_session: CanonicalSession,
        native_pkg: NativeSessionPackage,
        target_adapter: IHarnessAdapter,
        effective_cwd: str,
        cwd_remapped: bool,
        options: ImportOptions,
    ) -> ImportOutcome:
        target_harness = target_adapter.harness_id()
        counts = _count_session_events(canonical_session, canonical_session, 0)
        est_tokens = sum(estimate_event_tokens(ev) for ev in canonical_session.events)
        if options.dry_run:
            self._native_packers[target_harness].check_native(native_pkg)
            dry_report = VerificationReport(
                verified=True,
                expected_user_turns=counts.user_messages,
                actual_user_turns=0,
                expected_assistant_turns=counts.assistant_messages,
                actual_assistant_turns=0,
                expected_tool_exchanges=counts.tool_exchanges,
                actual_tool_exchanges=0,
                expected_rehitch_events=counts.subagent_runs_inlined,
                actual_rehitch_events=0,
            )
            resume_hint = options.output_bundle_path or effective_cwd
            return ImportOutcome(
                bundle_path=options.bundle_path,
                applied_mode="native",
                source_harness=manifest.source_harness,
                source_session_id=manifest.source_session_id,
                source_os=manifest.source_os,
                source_cwd=manifest.source_cwd,
                target_harness=target_harness,
                target_session_id="dry-run",
                target_path="",
                effective_cwd=effective_cwd,
                cwd_remapped=cwd_remapped,
                git=manifest.git,
                resume_command=target_adapter.resume_command("<target-id>", resume_hint),
                dry_run=True,
                estimated_tokens=est_tokens,
                counts=counts,
                verification=dry_report,
            )

        packer = self._native_packers[target_harness]
        journal = self._journal_factory()
        try:
            written = packer.unpack_native(
                native_pkg,
                canonical_session,
                effective_cwd,
                options,
                journal,
            )
            re_read = target_adapter.read_session(written.primary_path)
            report = verify_native_round_trip(
                canonical_session,
                re_read,
                target_harness,
                written.target_session_id,
                effective_cwd,
                self._workspace_resolver,
                written.renamed_ids,
            )
            if not report.verified:
                raise VerificationFailedError(
                    "Post-import read-back parity verification failed: "
                    + "; ".join(report.warnings)
                    + " Re-run with --mode canonical to import the bundle's neutral copy instead."
                )
            journal.commit()
        except BaseException:
            journal.rollback()
            raise

        return ImportOutcome(
            bundle_path=options.bundle_path,
            applied_mode="native",
            source_harness=manifest.source_harness,
            source_session_id=manifest.source_session_id,
            source_os=manifest.source_os,
            source_cwd=manifest.source_cwd,
            target_harness=written.target_harness,
            target_session_id=written.target_session_id,
            target_path=written.primary_path,
            sidecar_paths=written.sidecar_paths,
            effective_cwd=effective_cwd,
            cwd_remapped=cwd_remapped,
            git=manifest.git,
            resume_command=written.resume_command,
            dry_run=False,
            estimated_tokens=est_tokens,
            counts=counts,
            verification=report,
        )

    def import_bundle(self, options: ImportOptions) -> ImportOutcome:

        """

        Verify and install a portable `.rehitch` archive into a local harness store.


        Parameters
        ----------
        options : ImportOptions
            Bundle path, target harness, workspace override, restore mode, and dry-run flags.


        Returns
        -------
        ImportOutcome
            Installed target metadata, applied restore mode, verification status, and resume command.


        Raises
        ------
        SessionNotFoundError
            When the target harness is unregistered.
        RehitchError
            When a native restore is asked for and impossible, or an ID is to be preserved without one.

        """

        manifest, canonical_session, native_pkg = self._bundle_store.read_bundle(options.bundle_path)
        if not manifest.includes_memories:
            _refuse_denied_memories(canonical_session, native_pkg)
        target_harness = options.target_harness or manifest.source_harness
        target_adapter = self._adapters.get(target_harness)
        if target_adapter is None:
            raise SessionNotFoundError(f"Target harness not registered: {target_harness}")

        applied_mode = self._resolve_import_mode(manifest, target_harness, native_pkg, options)
        if options.preserve_session_id:
            if applied_mode == "canonical" or native_pkg is None:
                raise RehitchError(
                    "--preserve-id keeps an ID only while the bundle's original files are restored, and this import "
                    "rebuilds the session from its neutral copy. Drop --preserve-id to import it under a new ID."
                )
            _refuse_unkeepable_id(target_adapter, native_pkg.session_id)
        effective_cwd, cwd_remapped = self._resolve_import_workspace(manifest, options)

        if applied_mode == "native" and native_pkg is not None:
            return self._import_native(
                manifest,
                canonical_session,
                native_pkg,
                target_adapter,
                effective_cwd,
                cwd_remapped,
                options,
            )

        transfer_opts = TransferOptions(
            target_harness=target_harness,
            cwd_override=effective_cwd,
            dry_run=options.dry_run,
            exclude_current_turn=False,
            sync_memories=options.sync_memories,
            max_tokens=options.max_tokens,
            output_bundle_path=options.output_bundle_path,
            allow_untested_cli=options.allow_untested_cli,
            include_reasoning=options.include_reasoning,
            files=options.files,
        )
        outcome = self._transfer_service.transfer_loaded_session(canonical_session, transfer_opts)
        return ImportOutcome(
            bundle_path=options.bundle_path,
            applied_mode="canonical",
            source_harness=manifest.source_harness,
            source_session_id=manifest.source_session_id,
            source_os=manifest.source_os,
            source_cwd=manifest.source_cwd,
            target_harness=outcome.target_harness,
            target_session_id=outcome.target_session_id,
            target_path=outcome.target_path,
            sidecar_paths=outcome.sidecar_paths,
            archive_path=outcome.archive_path,
            effective_cwd=outcome.effective_cwd,
            cwd_remapped=cwd_remapped,
            git=manifest.git,
            resume_command=outcome.resume_command,
            dry_run=outcome.dry_run,
            estimated_tokens=outcome.estimated_tokens,
            counts=outcome.counts,
            verification=outcome.verification,
        )
