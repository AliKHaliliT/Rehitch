from collections.abc import Callable

import pytest

from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import (
    CorruptSessionError,
    RehitchError,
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
from rehitch.domain.schemas.bundles import (
    BundleManifest,
    ExportOptions,
    GitContextHint,
    ImportOptions,
    NativePayloadFile,
    NativeSessionPackage,
    SourceOsId,
)
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    ReasoningSummaryEvent,
    TimelineEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp, ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget
from rehitch.services.bundles import BundleService
from rehitch.services.transfer import TransferService


class _FakeJournal(ITransactionJournal):
    def __init__(self) -> None:
        self.committed = False
        self.rolled_back = False
        self.written: dict[str, bytes] = {}

    def write_bytes_exclusive(self, path: str, data: bytes) -> None:
        self.written[path] = data

    def replace_bytes_with_backup(self, path: str, data: bytes) -> None:
        self.written[path] = data

    def write_archive(self, archive_name: str, content: str) -> str:
        return archive_name

    def register_cleanup(self, callback: Callable[[], None]) -> None:
        _ = callback

    def commit(self) -> None:
        self.committed = True

    def rollback(self) -> None:
        self.rolled_back = True


class _FakeAdapter(IHarnessAdapter):
    def __init__(
        self,
        hid: HarnessId,
        session: CanonicalSession,
        *,
        readback_override: CanonicalSession | None = None,
    ) -> None:
        self._hid = hid
        self._session = session
        self._readback = readback_override
        self.written_sessions: list[CanonicalSession] = []

    def harness_id(self) -> HarnessId:
        return self._hid

    def detect_installation(self) -> tuple[bool, str]:
        return True, "fake"

    def default_token_budget(self) -> int:
        return 160_000

    def list_sessions(self, cwd_filter: str | None = None) -> list[SessionDescriptor]:
        _ = cwd_filter
        return [
            SessionDescriptor(
                session_id=self._session.session_id,
                harness=self._hid,
                source_path=self._session.source_path,
                cwd=self._session.cwd,
                title=self._session.title,
                updated_at=self._session.updated_at,
            )
        ]

    def owns_path(self, path: str) -> bool:
        return path == self._session.source_path

    def read_session(self, path_or_id: str) -> CanonicalSession:
        if path_or_id.startswith("/written/") and self._readback is not None:
            return self._readback
        if self.written_sessions and path_or_id.startswith("/written/"):
            return self.written_sessions[-1]
        return self._session

    def write_session(
        self,
        session: CanonicalSession,
        origin: OriginStamp,
        options: TransferOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:
        _ = origin
        _ = journal
        eff_cwd = options.cwd_override or session.cwd
        stored = session.model_copy(update={"cwd": eff_cwd, "source_harness": self._hid})
        self.written_sessions.append(stored)
        return WrittenTarget(
            target_harness=self._hid,
            target_session_id="new-target-id",
            primary_path=f"/written/{self._hid}/new-target-id",
            resume_command=f"{self._hid} --resume new-target-id",
        )

    def resume_command(self, target_session_id: str, cwd: str | None) -> str:
        _ = cwd
        return f"{self._hid} --resume {target_session_id}"


class _InMemoryBundleStore(IBundleArchiveStore):
    def __init__(self) -> None:
        self.items: dict[str, tuple[BundleManifest, CanonicalSession, NativeSessionPackage | None]] = {}

    def pack_bundle(
        self,
        manifest: BundleManifest,
        canonical_session: CanonicalSession,
        native_package: NativeSessionPackage | None,
    ) -> bytes:
        _ = manifest, canonical_session, native_package
        return b"zip-bytes"

    def refuse_taken_path(self, path: str) -> None:
        assert path

    def write_bundle(
        self,
        path: str,
        manifest: BundleManifest,
        canonical_session: CanonicalSession,
        native_package: NativeSessionPackage | None,
        journal: ITransactionJournal,
        *,
        overwrite: bool = False,
    ) -> tuple[int, str]:
        _ = overwrite
        journal.write_bytes_exclusive(path, b"zip-bytes")
        self.items[path] = (manifest, canonical_session, native_package)
        return 123, "b" * 64

    def read_manifest(self, path: str) -> BundleManifest:
        return self.items[path][0]

    def read_bundle(self, path: str) -> tuple[BundleManifest, CanonicalSession, NativeSessionPackage | None]:
        return self.items[path]


class _FakePacker(INativeSessionPacker):
    def __init__(self, hid: HarnessId) -> None:
        self._hid = hid
        self.unpack_calls: list[str] = []

    def harness_id(self) -> HarnessId:
        return self._hid

    def pack_native(
        self,
        source_path: str,
        session: CanonicalSession,
        *,
        include_memories: bool,
    ) -> NativeSessionPackage | None:
        _ = source_path
        _ = include_memories
        return NativeSessionPackage(
            harness=self._hid,
            session_id=session.session_id,
            source_cwd=session.cwd,
            files=(
                NativePayloadFile(
                    arcname=f"native/{self._hid}/primary.dat",
                    role="native_primary",
                    sidecar_kind="primary",
                    relpath="primary.dat",
                    data=b"native-raw-payload",
                ),
            ),
        )

    def check_native(self, package: NativeSessionPackage) -> None:
        assert package.files

    def unpack_native(
        self,
        package: NativeSessionPackage,
        canonical_session: CanonicalSession,
        effective_cwd: str,
        options: ImportOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:
        _ = canonical_session
        _ = options
        self.unpack_calls.append(effective_cwd)
        out = f"/written/{self._hid}/native-restored"
        journal.write_bytes_exclusive(out, b"restored")
        return WrittenTarget(
            target_harness=self._hid,
            target_session_id=package.session_id,
            primary_path=out,
            resume_command=f"{self._hid} --resume {package.session_id}",
        )


class _FakeWorkspaceResolver(IWorkspaceResolver):
    def __init__(
        self,
        *,
        existing_dirs: set[str],
        git_hint: GitContextHint | None = None,
        os_id: SourceOsId = "nt",
    ) -> None:
        self.existing_dirs = set(existing_dirs)
        self.git_hint = git_hint
        self._os = os_id

    def current_os(self) -> SourceOsId:
        return self._os

    def detect_git_context(self, cwd: str | None) -> GitContextHint | None:
        _ = cwd
        return self.git_hint

    def read_env_values(self, cwd: str | None) -> dict[str, str]:
        return {}

    def directory_exists(self, path: str) -> bool:
        return path in self.existing_dirs

    def ensure_directory(self, path: str) -> str:
        self.existing_dirs.add(path)
        return path

    def normalize_path(self, path: str) -> str:
        return path.rstrip("/\\")

    def paths_match(self, left: str | None, right: str | None) -> bool:
        if not left or not right:
            return False
        return left.rstrip("/\\") == right.rstrip("/\\")


class _RecordingWorkspaceResolver(_FakeWorkspaceResolver):
    def __init__(self, *, existing_dirs: set[str], os_id: SourceOsId) -> None:
        super().__init__(existing_dirs=existing_dirs, os_id=os_id)
        self.opened: list[str] = []

    def directory_exists(self, path: str) -> bool:
        self.opened.append(path)
        return super().directory_exists(path)

    def ensure_directory(self, path: str) -> str:
        self.opened.append(path)
        return super().ensure_directory(path)


def _bundle_service(
    session: CanonicalSession,
    resolver: IWorkspaceResolver,
    journals: list[_FakeJournal],
) -> BundleService:
    def _mk_journal() -> ITransactionJournal:
        journal = _FakeJournal()
        journals.append(journal)
        return journal

    claude = _FakeAdapter("claude", session)
    svc = BundleService(
        adapters={"claude": claude},
        transfer_service=TransferService({"claude": claude}, RehitchConfig(), _mk_journal),
        bundle_store=_InMemoryBundleStore(),
        native_packers={"claude": _FakePacker("claude")},
        workspace_resolver=resolver,
        config=RehitchConfig(),
        journal_factory=_mk_journal,
    )
    svc.export_session(session.source_path, "claude", ExportOptions(output_path="/bundles/b.rehitch"))
    journals.clear()
    return svc


def _make_session(*, cwd: str = r"D:\Work\proj", dangling: bool = False) -> CanonicalSession:
    prov = ProvenanceRef(
        source_harness="claude",
        source_session_id="11111111-1111-4111-8111-111111111111",
        record_index=0,
        native_record_type="user",
    )
    events: list[TimelineEvent] = [
        MemorySnapshotEvent(
            scope="project",
            category="project",
            title="MEMORY.md",
            content="Keep pricing exact.",
            source_path="/mem/MEMORY.md",
            turn_index=0,
            provenance=prov,
        ),
        UserMessageEvent(text="Check discount logic", turn_index=0, timestamp="2026-12-20T10:00:00.000Z", provenance=prov),
        ReasoningSummaryEvent(
            summary_text="",
            opaque_signature_omitted=True,
            turn_index=0,
            timestamp="2026-12-20T10:00:05.000Z",
            provenance=prov,
        ),
        AssistantMessageEvent(
            text="Discount logic verified.",
            model="claude-sonnet-5-5",
            turn_index=0,
            timestamp="2026-12-20T10:00:10.000Z",
            provenance=prov,
        ),
    ]
    if dangling:
        events.append(
            UserMessageEvent(
                text="/rehitch codex",
                turn_index=1,
                timestamp="2026-12-20T10:00:20.000Z",
                provenance=prov,
            )
        )
    return CanonicalSession(
        session_id="11111111-1111-4111-8111-111111111111",
        source_harness="claude",
        source_path="/src/claude/11111111.jsonl",
        source_sha256="c" * 64,
        cwd=cwd,
        title="Discount Audit",
        primary_model="claude-sonnet-5-5",
        git_branch="main",
        events=tuple(events),
        raw_record_count=len(events),
    )


def test_import_bundle_refuses_missing_workspace_with_git_hints_and_zero_writes() -> None:
    session = _make_session(cwd=r"D:\Work\proj")
    claude = _FakeAdapter("claude", session)
    codex = _FakeAdapter("codex", session)
    store = _InMemoryBundleStore()
    journals: list[_FakeJournal] = []

    def _mk_journal() -> ITransactionJournal:
        j = _FakeJournal()
        journals.append(j)
        return j

    export_resolver = _FakeWorkspaceResolver(
        existing_dirs={r"D:\Work\proj"},
        git_hint=GitContextHint(remote_url="https://github.com/org/proj.git", branch="main"),
        os_id="nt",
    )
    transfer_svc = TransferService({"claude": claude, "codex": codex}, RehitchConfig(), _mk_journal)
    export_svc = BundleService(
        adapters={"claude": claude, "codex": codex},
        transfer_service=transfer_svc,
        bundle_store=store,
        native_packers={"claude": _FakePacker("claude")},
        workspace_resolver=export_resolver,
        config=RehitchConfig(),
        journal_factory=_mk_journal,
    )
    exported = export_svc.export_session(
        session.source_path,
        "claude",
        ExportOptions(output_path="/bundles/proj.rehitch"),
    )
    assert exported.mode == "hybrid"
    assert exported.includes_opaque_signatures is True

    # Simulate Machine 2 (macOS) where D:\Work\proj does not exist.
    machine2_resolver = _FakeWorkspaceResolver(existing_dirs={"/Users/ali/code/proj"}, os_id="darwin")
    import_svc = BundleService(
        adapters={"claude": claude, "codex": codex},
        transfer_service=transfer_svc,
        bundle_store=store,
        native_packers={"claude": _FakePacker("claude")},
        workspace_resolver=machine2_resolver,
        config=RehitchConfig(),
        journal_factory=_mk_journal,
    )
    before_journals = len(journals)
    with pytest.raises(WorkspaceResolutionError) as exc_info:
        import_svc.import_bundle(ImportOptions(bundle_path="/bundles/proj.rehitch"))

    assert exc_info.value.source_cwd == r"D:\Work\proj"
    assert exc_info.value.source_os == "nt"
    assert exc_info.value.git_remote == "https://github.com/org/proj.git"
    assert exc_info.value.git_branch == "main"
    assert len(journals) == before_journals

    # Explicit --cwd pointing to a nonexistent folder without --create-cwd also fails loudly with zero writes.
    with pytest.raises(WorkspaceResolutionError, match="--create-cwd") as override_exc:
        import_svc.import_bundle(
            ImportOptions(bundle_path="/bundles/proj.rehitch", cwd_override="/Users/ali/missing-dir")
        )
    assert override_exc.value.source_cwd == r"D:\Work\proj"
    assert len(journals) == before_journals

    # --create-cwd --dry-run validates without creating the missing folder.
    dry_res = import_svc.import_bundle(
        ImportOptions(
            bundle_path="/bundles/proj.rehitch",
            cwd_override="/Users/ali/missing-dir",
            create_cwd=True,
            dry_run=True,
        )
    )
    assert dry_res.dry_run is True
    assert machine2_resolver.directory_exists("/Users/ali/missing-dir") is False


@pytest.mark.parametrize(
    "share",
    [r"\\localhost\share\proj", "//localhost/share/proj", r"\/localhost/share/proj", r"\??\UNC\localhost\share\proj"],
)
def test_import_opens_a_network_workspace_only_when_the_user_names_it(share: str) -> None:
    resolver = _RecordingWorkspaceResolver(existing_dirs={share}, os_id="nt")
    journals: list[_FakeJournal] = []
    svc = _bundle_service(_make_session(cwd=share), resolver, journals)

    with pytest.raises(WorkspaceResolutionError) as refused:
        svc.import_bundle(ImportOptions(bundle_path="/bundles/b.rehitch"))
    assert resolver.opened == []
    assert journals == []
    assert refused.value.source_cwd == share
    message = str(refused.value)
    assert "is a network path" in message
    assert "--cwd" in message
    assert "does not exist" not in message

    bound = svc.import_bundle(ImportOptions(bundle_path="/bundles/b.rehitch", cwd_override=share))
    assert resolver.opened == [share]
    assert bound.effective_cwd == share
    assert bound.cwd_remapped is False


def test_import_under_a_local_cwd_never_opens_the_network_workspace_of_the_bundle() -> None:
    resolver = _RecordingWorkspaceResolver(existing_dirs={r"D:\Work\proj"}, os_id="nt")
    session = _make_session(cwd="//localhost/share/proj")
    svc = _bundle_service(session, resolver, [])
    preview = svc.import_bundle(
        ImportOptions(bundle_path="/bundles/b.rehitch", cwd_override=r"D:\Work\proj", dry_run=True)
    )
    assert resolver.opened == [r"D:\Work\proj"]
    assert preview.cwd_remapped is True


@pytest.mark.parametrize(
    ("os_id", "relative"),
    [("linux", "~"), ("linux", "."), ("linux", "proj"), ("nt", "~"), ("nt", "C:"), ("nt", "C:proj"), ("nt", "\\proj")],
)
def test_import_never_binds_a_workspace_that_depends_on_where_it_runs(os_id: SourceOsId, relative: str) -> None:
    resolver = _FakeWorkspaceResolver(existing_dirs={relative}, os_id=os_id)
    svc = _bundle_service(_make_session(cwd=relative), resolver, [])
    with pytest.raises(WorkspaceResolutionError, match="--cwd"):
        svc.import_bundle(ImportOptions(bundle_path="/bundles/b.rehitch"))


def test_import_binds_the_normalized_form_of_the_workspace_a_bundle_names() -> None:
    resolver = _FakeWorkspaceResolver(existing_dirs={"/work/proj/"}, os_id="linux")
    svc = _bundle_service(_make_session(cwd="/work/proj/"), resolver, [])
    assert svc.import_bundle(ImportOptions(bundle_path="/bundles/b.rehitch")).effective_cwd == "/work/proj"


def test_posix_import_still_binds_a_workspace_spelled_with_a_doubled_slash() -> None:
    resolver = _RecordingWorkspaceResolver(existing_dirs={"//workspace/proj"}, os_id="linux")
    svc = _bundle_service(_make_session(cwd="//workspace/proj"), resolver, [])
    bound = svc.import_bundle(ImportOptions(bundle_path="/bundles/b.rehitch"))
    assert bound.effective_cwd == "//workspace/proj"


def test_dry_run_does_not_promise_an_id_the_import_would_refuse() -> None:
    resolver = _FakeWorkspaceResolver(existing_dirs={r"D:\Work\proj"})
    session = _make_session().model_copy(update={"session_id": "../../../escape"})
    svc = _bundle_service(session, resolver, [])
    with pytest.raises(CorruptSessionError, match="Drop --preserve-id"):
        svc.import_bundle(ImportOptions(bundle_path="/bundles/b.rehitch", dry_run=True, preserve_session_id=True))
    assert svc.import_bundle(ImportOptions(bundle_path="/bundles/b.rehitch", dry_run=True)).dry_run is True


@pytest.mark.parametrize("dry_run", [False, True])
@pytest.mark.parametrize("rebuilds", [{"mode": "canonical"}, {"max_tokens": 5000}, {"include_reasoning": False}])
def test_preserved_id_is_refused_with_nothing_created_when_the_session_is_rebuilt(
    rebuilds: dict[str, object], dry_run: bool
) -> None:
    resolver = _FakeWorkspaceResolver(existing_dirs={r"D:\Work\proj"})
    journals: list[_FakeJournal] = []
    svc = _bundle_service(_make_session(), resolver, journals)
    asked = ImportOptions.model_validate(
        {
            "bundle_path": "/bundles/b.rehitch",
            "cwd_override": r"D:\Work\new",
            "create_cwd": True,
            "preserve_session_id": True,
            "dry_run": dry_run,
            **rebuilds,
        }
    )
    with pytest.raises(RehitchError, match="Drop --preserve-id"):
        svc.import_bundle(asked)
    assert resolver.existing_dirs == {r"D:\Work\proj"}
    assert journals == []
    assert svc.import_bundle(asked.model_copy(update={"preserve_session_id": False})).applied_mode == "canonical"


def test_export_canonical_only_and_exclude_current_turn_strip_native_and_signatures() -> None:
    session = _make_session(dangling=True)
    claude = _FakeAdapter("claude", session)
    store = _InMemoryBundleStore()
    resolver = _FakeWorkspaceResolver(existing_dirs={r"D:\Work\proj"})
    transfer_svc = TransferService({"claude": claude}, RehitchConfig(), _FakeJournal)
    svc = BundleService(
        adapters={"claude": claude},
        transfer_service=transfer_svc,
        bundle_store=store,
        native_packers={"claude": _FakePacker("claude")},
        workspace_resolver=resolver,
        config=RehitchConfig(),
        journal_factory=_FakeJournal,
    )

    out_canon = svc.export_session(
        session.source_path,
        "claude",
        ExportOptions(
            output_path="/bundles/canon.rehitch",
            include_native=False,
            include_memories=False,
        ),
    )
    assert out_canon.mode == "canonical"
    assert out_canon.includes_native is False
    assert out_canon.includes_opaque_signatures is False
    assert out_canon.counts.memories_carried == 0

    # Trimming a dangling turn also falls back cleanly to canonical mode so native and canonical stay consistent.
    out_trimmed = svc.export_session(
        session.source_path,
        "claude",
        ExportOptions(
            output_path="/bundles/trimmed.rehitch",
            include_native=True,
            exclude_current_turn=True,
        ),
    )
    assert out_trimmed.mode == "canonical"
    assert out_trimmed.counts.interrupted_events_trimmed == 1


def test_import_mode_selection_and_invalid_native_override_errors() -> None:
    session = _make_session(cwd="/Users/ali/proj")
    remapped_readback = session.model_copy(update={"cwd": "/Users/ali/proj2"})
    claude = _FakeAdapter("claude", session, readback_override=remapped_readback)
    codex = _FakeAdapter("codex", session)
    packer = _FakePacker("claude")
    store = _InMemoryBundleStore()
    resolver = _FakeWorkspaceResolver(existing_dirs={"/Users/ali/proj", "/Users/ali/proj2"}, os_id="darwin")
    transfer_svc = TransferService({"claude": claude, "codex": codex}, RehitchConfig(), _FakeJournal)
    svc = BundleService(
        adapters={"claude": claude, "codex": codex},
        transfer_service=transfer_svc,
        bundle_store=store,
        native_packers={"claude": packer},
        workspace_resolver=resolver,
        config=RehitchConfig(),
        journal_factory=_FakeJournal,
    )
    svc.export_session(session.source_path, "claude", ExportOptions(output_path="/bundles/h.rehitch"))
    svc.export_session(
        session.source_path,
        "claude",
        ExportOptions(output_path="/bundles/c.rehitch", include_native=False),
    )

    # Same harness + auto -> native bare restore.
    native_res = svc.import_bundle(
        ImportOptions(bundle_path="/bundles/h.rehitch", cwd_override="/Users/ali/proj2")
    )
    assert native_res.applied_mode == "native"
    assert native_res.cwd_remapped is True
    assert packer.unpack_calls == ["/Users/ali/proj2"]

    # Cross harness + auto -> canonical conversion.
    cross_res = svc.import_bundle(
        ImportOptions(bundle_path="/bundles/h.rehitch", target_harness="codex", cwd_override="/Users/ali/proj2")
    )
    assert cross_res.applied_mode == "canonical"
    assert cross_res.target_harness == "codex"

    # Explicit --mode native across harnesses fails loudly.
    with pytest.raises(RehitchError, match="Native bare import requires"):
        svc.import_bundle(
            ImportOptions(
                bundle_path="/bundles/h.rehitch",
                target_harness="codex",
                mode="native",
                cwd_override="/Users/ali/proj2",
            )
        )

    # Explicit --mode native on canonical-only bundle fails loudly.
    with pytest.raises(RehitchError, match="does not carry raw native files"):
        svc.import_bundle(
            ImportOptions(
                bundle_path="/bundles/c.rehitch",
                target_harness="claude",
                mode="native",
                cwd_override="/Users/ali/proj2",
            )
        )


@pytest.mark.parametrize(
    ("wrong", "reason"),
    [({"cwd": "/wrong/path"}, "Workspace CWD"), ({"session_id": "a-stored-session"}, "Session ID")],
)
def test_native_import_that_reads_back_another_workspace_or_session_is_rolled_back(
    wrong: dict[str, str], reason: str
) -> None:
    session = _make_session(cwd="/Users/ali/proj")
    wrong_readback = session.model_copy(update={"cwd": "/Users/ali/proj2", **wrong})
    claude = _FakeAdapter("claude", session, readback_override=wrong_readback)
    store = _InMemoryBundleStore()
    journals: list[_FakeJournal] = []

    def _mk_journal() -> ITransactionJournal:
        j = _FakeJournal()
        journals.append(j)
        return j

    resolver = _FakeWorkspaceResolver(existing_dirs={"/Users/ali/proj", "/Users/ali/proj2"}, os_id="darwin")
    transfer_svc = TransferService({"claude": claude}, RehitchConfig(), _mk_journal)
    svc = BundleService(
        adapters={"claude": claude},
        transfer_service=transfer_svc,
        bundle_store=store,
        native_packers={"claude": _FakePacker("claude")},
        workspace_resolver=resolver,
        config=RehitchConfig(),
        journal_factory=_mk_journal,
    )
    svc.export_session(session.source_path, "claude", ExportOptions(output_path="/bundles/h.rehitch"))

    only_reason = rf"failed: \[claude\] {reason} mismatch[^;]* Re-run with --mode canonical"
    with pytest.raises(VerificationFailedError, match=only_reason):
        svc.import_bundle(ImportOptions(bundle_path="/bundles/h.rehitch", cwd_override="/Users/ali/proj2"))

    assert journals[-1].rolled_back is True
    assert journals[-1].committed is False
