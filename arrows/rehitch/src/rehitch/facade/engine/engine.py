from collections.abc import Sequence
from datetime import UTC, datetime

from rehitch.adapters.filesystem import normalize_cwd_path, paths_match
from rehitch.core.config import FileKind, RehitchConfig
from rehitch.domain.exceptions import RehitchError, SessionNotFoundError
from rehitch.domain.interfaces import ICatalogStore, IHarnessAdapter, ISkillInstaller
from rehitch.domain.schemas.bundles import ExportFormat, ExportOptions, ImportMode, ImportOptions
from rehitch.domain.schemas.provenance import HARNESS_IDS, HarnessId
from rehitch.domain.schemas.sessions import SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, TurnRange
from rehitch.facade.schemas import (
    BundleInspectReport,
    CleanReport,
    ExportReport,
    ImportReport,
    ProviderStatusReport,
    SessionInspectReport,
    SessionSummaryReport,
    SkillActionReport,
    SkillInitReport,
    TransferReport,
)
from rehitch.facade.translators import (
    descriptor_to_report,
    export_outcome_to_report,
    import_outcome_to_report,
    manifest_to_inspect_report,
    outcome_to_clean_report,
    outcome_to_transfer_report,
    session_to_inspect_report,
)
from rehitch.services.bundles import BundleService
from rehitch.services.catalog import CatalogService
from rehitch.services.transfer import TransferService
from rehitch.services.upkeep import CopyService


def _parse_sort_epoch(ts: str | None) -> float:
    if not ts or not ts.strip():
        return -1.0
    try:
        dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except ValueError:
        return -1.0
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).timestamp()


def _session_sort_key(desc: SessionDescriptor, prioritize_cwd: str | None) -> tuple[int, float, str]:
    cwd_rank = 0 if (prioritize_cwd is not None and paths_match(desc.cwd, prioritize_cwd)) else 1
    return (cwd_rank, -_parse_sort_epoch(desc.updated_at), desc.session_id)


class RehitchEngine:

    """

    High-level synchronous Python facade orchestrating discovery, inspection, transfers, portable bundles, catalog search, and skill installation.


    Usage
    -----
    Obtain a `RehitchEngine` through `RehitchEngineBuilder` so all ports are
    validated at construction and all returned values are public facade reports.
    ```python
    from rehitch import RehitchEngineBuilder

    engine = RehitchEngineBuilder().build()
    for status in engine.providers():
        print(status.harness, status.installed)
    ```

    """

    def __init__(
        self,
        *,
        config: RehitchConfig,
        adapters: dict[HarnessId, IHarnessAdapter],
        store_paths: dict[HarnessId, str],
        catalog_store: ICatalogStore,
        catalog_service: CatalogService,
        transfer_service: TransferService,
        bundle_service: BundleService,
        copy_service: CopyService,
        skill_installer: ISkillInstaller,
    ) -> None:

        """

        Bind configured domain services and adapters behind typed facade methods.


        Parameters
        ----------
        config : RehitchConfig
            Runtime size bounds and token budgets.
        adapters : dict[HarnessId, IHarnessAdapter]
            Registered adapter instances keyed by canonical harness identifier.
        store_paths : dict[HarnessId, str]
            Resolved local storage paths keyed by harness identifier.
        catalog_store : ICatalogStore
            Local metadata store backing catalog queries.
        catalog_service : CatalogService
            Catalog indexing and search orchestrator.
        transfer_service : TransferService
            Transactional session transfer pipeline.
        bundle_service : BundleService
            Portable cross-machine `.rehitch` export and import orchestrator.
        copy_service : CopyService
            Keeper of what earlier transfers made.
        skill_installer : ISkillInstaller
            Multi-harness `/rehitch` skill installer.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._config = config
        self._adapters = adapters
        self._store_paths = store_paths
        self._catalog_store = catalog_store
        self._catalog_service = catalog_service
        self._transfer_service = transfer_service
        self._bundle_service = bundle_service
        self._copy_service = copy_service
        self._skill_installer = skill_installer

    def providers(self) -> tuple[ProviderStatusReport, ...]:

        """

        Report availability, CLI version or store presence, and storage path for every harness.


        Parameters
        ----------
        None.


        Returns
        -------
        statuses : tuple[ProviderStatusReport, ...]
            Ordered status entries across all four harnesses.


        Raises
        ------
        None.

        """

        reports: list[ProviderStatusReport] = []
        for hid in HARNESS_IDS:
            adapter = self._adapters.get(hid)
            if adapter is None:
                reports.append(
                    ProviderStatusReport(
                        harness=hid,
                        installed=False,
                        detail="not registered",
                        store_path=self._store_paths.get(hid, ""),
                    )
                )
                continue
            ok, detail = adapter.detect_installation()
            reports.append(
                ProviderStatusReport(
                    harness=hid,
                    installed=ok,
                    detail=detail,
                    store_path=self._store_paths.get(hid, ""),
                )
            )
        return tuple(reports)

    def list_sessions(
        self,
        *,
        harness: HarnessId | None = None,
        cwd: str | None = None,
        limit: int | None = None,
        include_subagents: bool = False,
        prioritize_cwd: str | None = None,
    ) -> tuple[SessionSummaryReport, ...]:

        """

        List discoverable local sessions sorted by workspace match and modification time.


        Parameters
        ----------
        harness : HarnessId | None
            Optional source harness filter.
        cwd : str | None
            Optional working-directory filter restricting returned sessions.
        limit : int | None
            Maximum number of entries returned (`RehitchConfig.default_search_limit` when omitted).
        include_subagents : bool
            Whether delegated subagent sessions should be included alongside top-level sessions.
        prioritize_cwd : str | None
            Optional active workspace ranked first before applying `limit`.


        Returns
        -------
        sessions : tuple[SessionSummaryReport, ...]
            Public summary reports ordered by workspace match then newest timestamp first.


        Raises
        ------
        SessionNotFoundError
            When an explicit `harness` filter is not registered in this engine.

        """

        if harness is not None:
            if harness not in self._adapters:
                raise SessionNotFoundError(f"Harness '{harness}' is not registered.")
            selected = [self._adapters[harness]]
        else:
            selected = list(self._adapters.values())
        items = [
            desc
            for adapter in selected
            for desc in adapter.list_sessions(cwd_filter=cwd)
            if include_subagents or not desc.is_subagent
        ]
        items.sort(key=lambda d: _session_sort_key(d, prioritize_cwd))
        effective_limit = self._config.default_search_limit if limit is None else max(1, limit)
        return tuple(descriptor_to_report(item) for item in items[:effective_limit])

    def inspect(
        self,
        target: str,
        *,
        harness: HarnessId | None = None,
        cwd: str | None = None,
        verbose: bool = False,
        list_turns: bool = False,
    ) -> SessionInspectReport:

        """

        Inspect structural event counts, model history, and token estimate without writing targets.


        Parameters
        ----------
        target : str
            Session file path, ID, unique ID prefix, or `--latest` selector.
        harness : HarnessId | None
            Optional source harness constraint.
        cwd : str | None
            Optional workspace filter used when `target` is `--latest`.
        verbose : bool
            Whether short event preview lines should populate `preview_events`.
        list_turns : bool
            Whether `turns` should list every turn with its number and the start of its prompt.


        Returns
        -------
        SessionInspectReport
            Public inspection report for the resolved session.


        Raises
        ------
        None.

        """

        adapter, resolved = self._transfer_service.resolve_source(
            source_spec=target,
            source_harness=harness,
            cwd_filter=cwd if target == "--latest" else None,
        )
        session = adapter.read_session(resolved)
        return session_to_inspect_report(session, include_preview=verbose, list_turns=list_turns)

    def transfer(
        self,
        source_spec: str,
        target_harness: HarnessId,
        *,
        source_harness: HarnessId | None = None,
        cwd_override: str | None = None,
        dry_run: bool = False,
        exclude_current_turn: bool = False,
        sync_memories: bool = False,
        max_tokens: int | None = None,
        output_bundle_path: str | None = None,
        allow_untested_cli: bool = False,
        include_reasoning: bool | None = None,
        files: Sequence[FileKind] | None = None,
        turns: tuple[int, int | None] | None = None,
        replace: bool = False,
    ) -> TransferReport:

        """

        Convert a session across harnesses with provenance preservation and read-back parity verification.


        Parameters
        ----------
        source_spec : str
            Path on disk, exact session ID, minimum six-character prefix, or `--latest`.
        target_harness : HarnessId
            Destination harness identifier.
        source_harness : HarnessId | None
            Optional source harness restriction.
        cwd_override : str | None
            Optional working directory override applied on the target session.
        dry_run : bool
            Validate and compute counts without committing changes on disk.
        exclude_current_turn : bool
            Strip an active `/rehitch` prompt turn at the tail before transferring.
        sync_memories : bool
            Also synchronize portable memory snapshots into native target memory stores.
        max_tokens : int | None
            Override the target harness default token budget.
        output_bundle_path : str | None
            Write OpenCode standalone JSON bundles to a caller-selected path.
        allow_untested_cli : bool
            Bypass untested CLI version guards on targets such as `agy`.
        include_reasoning : bool | None
            Override whether reasoning summaries are inlined (`None` omits them for Claude and keeps them elsewhere).
        files : Sequence[FileKind] | None
            Kinds of attached files to carry (`None` follows the settings, and keeps all within one harness).
        turns : tuple[int, int | None] | None
            First and last turn to keep, counted from one, with `None` for an open end.
        replace : bool
            Back up and remove the copy an earlier transfer of this session made, if nobody touched it.


        Returns
        -------
        TransferReport
            Complete verified transfer summary including counts and native resume command.


        Raises
        ------
        None.

        """

        options = TransferOptions(
            target_harness=target_harness,
            # A harness files a session under its absolute workspace, so "." would belong to no project.
            cwd_override=normalize_cwd_path(cwd_override) if cwd_override else None,
            dry_run=dry_run,
            exclude_current_turn=exclude_current_turn,
            sync_memories=sync_memories,
            max_tokens=max_tokens,
            output_bundle_path=output_bundle_path,
            allow_untested_cli=allow_untested_cli,
            include_reasoning=include_reasoning,
            files=tuple(files) if files is not None else None,
            turns=TurnRange(first=turns[0], last=turns[1]) if turns is not None else None,
            replace=replace,
        )
        outcome = self._transfer_service.transfer(
            source_spec=source_spec,
            source_harness=source_harness,
            options=options,
        )
        return outcome_to_transfer_report(self._copy_service.settle(outcome, options))

    def clean(self, *, delete: bool = False) -> CleanReport:

        """

        Find backups past their time and archives no session mentions, and delete them if asked.


        Parameters
        ----------
        delete : bool
            Whether to delete what was found, or only to list it.


        Returns
        -------
        report : CleanReport
            Files that go and files that stay.


        Raises
        ------
        None.

        """

        return outcome_to_clean_report(self._copy_service.clean(delete=delete))

    def export_session(
        self,
        source_spec: str,
        output_path: str,
        *,
        source_harness: HarnessId | None = None,
        cwd_filter: str | None = None,
        include_native: bool = True,
        include_memories: bool = True,
        exclude_current_turn: bool = False,
        dry_run: bool = False,
        overwrite: bool = False,
        redact: bool = False,
        turns: tuple[int, int | None] | None = None,
        export_format: ExportFormat = "rehitch",
        shorten: bool = False,
    ) -> ExportReport:

        """

        Export one local session into a self-contained portable `.rehitch` archive for cross-machine transfer.


        Parameters
        ----------
        source_spec : str
            Path on disk, exact session ID, minimum six-character prefix, or `--latest`.
        output_path : str
            Destination `.rehitch` archive file path.
        source_harness : HarnessId | None
            Optional source harness restriction.
        cwd_filter : str | None
            Optional workspace filter applied when `source_spec` is `--latest`.
        include_native : bool
            Include raw harness-native files for bare same-harness moves when `True`; canonical-only when `False`.
        include_memories : bool
            Include workspace memories inside the archive.
        exclude_current_turn : bool
            Trim an unsettled trailing prompt turn before packaging.
        dry_run : bool
            Validate and compute bundle metadata without writing to disk.
        overwrite : bool
            Replace an existing archive file at `output_path` safely via rollback backup.
        redact : bool
            Put labels in the place of the secrets that are found, and leave the harness's original files out.
        turns : tuple[int, int | None] | None
            First and last turn to keep, counted from one, with `None` for an open end; leaves the original files out.
        export_format : ExportFormat
            `rehitch` for a bundle that can be imported, `markdown` for a transcript that anybody can read, or `atif`
            for a trajectory that evaluation and training tools read.
        shorten : bool
            Write one line for each tool call of a transcript instead of everything it was given and returned.


        Returns
        -------
        ExportReport
            Verified archive path, mode, SHA-256 digest, git hints, and event counts.


        Raises
        ------
        RehitchError
            When `shorten` is asked for in another format than `markdown`.

        """

        if shorten and export_format != "markdown":
            raise RehitchError("`--short` shortens a transcript, so it needs `--format markdown`.")
        options = ExportOptions(
            output_path=output_path,
            include_native=include_native,
            include_memories=include_memories,
            exclude_current_turn=exclude_current_turn,
            dry_run=dry_run,
            overwrite=overwrite,
            redact=redact,
            turns=TurnRange(first=turns[0], last=turns[1]) if turns is not None else None,
            format=export_format,
            shorten=shorten,
        )
        outcome = self._bundle_service.export_session(
            source_spec=source_spec,
            source_harness=source_harness,
            options=options,
            cwd_filter=cwd_filter,
        )
        return export_outcome_to_report(outcome)

    def inspect_bundle(self, bundle_path: str) -> BundleInspectReport:

        """

        Inspect manifest metadata, source OS, git hints, and payload accounting of a `.rehitch` archive.


        Parameters
        ----------
        bundle_path : str
            Path to an existing `.rehitch` archive file.


        Returns
        -------
        BundleInspectReport
            Validated manifest inspection summary.


        Raises
        ------
        None.

        """

        manifest = self._bundle_service.inspect_bundle(bundle_path)
        return manifest_to_inspect_report(bundle_path, manifest)

    def import_bundle(
        self,
        bundle_path: str,
        *,
        target_harness: HarnessId | None = None,
        cwd_override: str | None = None,
        create_cwd: bool = False,
        mode: ImportMode = "auto",
        preserve_session_id: bool = False,
        sync_memories: bool = False,
        dry_run: bool = False,
        max_tokens: int | None = None,
        output_bundle_path: str | None = None,
        allow_untested_cli: bool = False,
        include_reasoning: bool | None = None,
        files: Sequence[FileKind] | None = None,
    ) -> ImportReport:

        """

        Verify and install a portable `.rehitch` archive into a local harness store with workspace remapping.


        Parameters
        ----------
        bundle_path : str
            Path to an existing `.rehitch` archive file.
        target_harness : HarnessId | None
            Destination harness; defaults to the bundle's original source harness when omitted.
        cwd_override : str | None
            Local workspace directory binding the imported session on this machine.
        create_cwd : bool
            Create `cwd_override` on disk when it does not yet exist.
        mode : ImportMode
            Restore strategy (`"auto"`, `"native"`, or `"canonical"`).
        preserve_session_id : bool
            Keep original session ID on bare native restore instead of minting a fresh UUID; refused for an
            ID outside the target harness's own form or already in its store, and for an import that
            rebuilds the session.
        sync_memories : bool
            Write carried memories into the target harness's native memory files.
        dry_run : bool
            Validate archive, workspace, and counts without modifying target stores.
        max_tokens : int | None
            Override the target token budget (triggers canonical pipeline).
        output_bundle_path : str | None
            Write OpenCode standalone bundles to a caller-selected path.
        allow_untested_cli : bool
            Bypass untested CLI version guards on targets such as `agy`.
        include_reasoning : bool | None
            Explicit reasoning summary override (triggers canonical pipeline).
        files : Sequence[FileKind] | None
            Kinds of attached files to carry (`None` follows the settings, and keeps all within one harness).


        Returns
        -------
        ImportReport
            Verified import summary including applied mode, workspace remapping, counts, and resume command.


        Raises
        ------
        None.

        """

        options = ImportOptions(
            bundle_path=bundle_path,
            target_harness=target_harness,
            cwd_override=cwd_override,
            create_cwd=create_cwd,
            mode=mode,
            preserve_session_id=preserve_session_id,
            sync_memories=sync_memories,
            dry_run=dry_run,
            max_tokens=max_tokens,
            output_bundle_path=output_bundle_path,
            allow_untested_cli=allow_untested_cli,
            include_reasoning=include_reasoning,
            files=tuple(files) if files is not None else None,
        )
        outcome = self._bundle_service.import_bundle(options)
        return import_outcome_to_report(outcome)

    def refresh_catalog(self, *, cwd_filter: str | None = None) -> dict[HarnessId, int]:

        """

        Incrementally index all local harness stores into SQLite metadata storage.


        Parameters
        ----------
        cwd_filter : str | None
            Optional workspace path restriction during discovery.


        Returns
        -------
        counts : dict[HarnessId, int]
            Count of newly inserted or updated session rows per harness.


        Raises
        ------
        None.

        """

        return self._catalog_service.refresh(cwd_filter=cwd_filter)

    def search_catalog(
        self,
        query: str | None = None,
        *,
        harness: HarnessId | None = None,
        cwd: str | None = None,
        include_paths: bool = False,
        limit: int | None = None,
    ) -> tuple[SessionSummaryReport, ...]:

        """

        Search cached session metadata without scanning transcript bodies on disk.


        Parameters
        ----------
        query : str | None
            Whitespace-tokenized search query matching titles and IDs.
        harness : HarnessId | None
            Optional harness filter.
        cwd : str | None
            Optional working-directory filter matched with normalized path semantics.
        include_paths : bool
            Include `cwd` and `source_path` columns during token matching.
        limit : int | None
            Maximum results returned (`RehitchConfig.default_search_limit` when omitted).


        Returns
        -------
        matches : tuple[SessionSummaryReport, ...]
            Matching session metadata summaries.


        Raises
        ------
        None.

        """

        effective_limit = self._config.default_search_limit if limit is None else max(1, limit)
        rows = self._catalog_service.search(
            query=query,
            harness=harness,
            cwd=cwd,
            include_paths=include_paths,
            limit=effective_limit,
        )
        return tuple(descriptor_to_report(row) for row in rows)

    def init_skills(self, *, uninstall: bool = False, dry_run: bool = False) -> SkillInitReport:

        """

        Install or safely remove managed `/rehitch/SKILL.md` commands across all configured harnesses.


        Parameters
        ----------
        uninstall : bool
            Remove only `rehitch`-managed skill files rather than installing them.
        dry_run : bool
            Preview actions without modifying disk files.


        Returns
        -------
        SkillInitReport
            Per-harness summary of installed, skipped, unchanged, or removed files.


        Raises
        ------
        None.

        """

        raw_actions = (
            self._skill_installer.uninstall_all(dry_run=dry_run)
            if uninstall
            else self._skill_installer.install_all(dry_run=dry_run)
        )
        return SkillInitReport(
            dry_run=dry_run,
            uninstall=uninstall,
            actions=tuple(SkillActionReport(harness=h, path=p, status=s) for h, p, s in raw_actions),
        )
