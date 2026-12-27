from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from rehitch.domain.schemas.provenance import HarnessId


class ProviderStatusReport(BaseModel):

    """

    Availability status and local store path reported for one supported harness.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    harness: HarnessId
    installed: bool
    detail: str
    store_path: str


class SessionSummaryReport(BaseModel):

    """

    Public lightweight session summary returned by listings and catalog searches.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    session_id: str
    harness: HarnessId
    source_path: str
    cwd: str | None = None
    title: str | None = None
    primary_model: str | None = None
    started_at: str | None = None
    updated_at: str | None = None
    byte_size: int = 0
    is_subagent: bool = False
    parent_session_id: str | None = None


class TurnReport(BaseModel):

    """

    One turn of a session as a listing shows it.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    number: int
    prompt: str
    tool_exchanges: int = 0


class SessionInspectReport(BaseModel):

    """

    Structural inspection summary computed for one discoverable local session.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    session_id: str
    harness: HarnessId
    source_path: str
    cwd: str | None = None
    title: str | None = None
    primary_model: str | None = None
    models_used: tuple[str, ...] = ()
    user_turns: int = 0
    assistant_turns: int = 0
    tool_exchanges: int = 0
    reasoning_summaries: int = 0
    state_switches: int = 0
    subagent_runs: int = 0
    artifacts: int = 0
    memories: int = 0
    compactions: int = 0
    estimated_tokens: int = 0
    needs_boundary_trim: bool = False
    origin_hops: int = 0
    preview_events: tuple[str, ...] = ()
    turns: tuple[TurnReport, ...] = ()


class TransferCountsReport(BaseModel):

    """

    Public facade accounting of preserved, transformed, and trimmed session elements.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    user_messages: int = 0
    assistant_messages: int = 0
    tool_exchanges: int = 0
    reasoning_summaries_inlined: int = 0
    opaque_signatures_stripped: int = 0
    state_switches_preserved: int = 0
    subagent_runs_inlined: int = 0
    artifacts_materialized: int = 0
    memories_carried: int = 0
    compactions_emitted: int = 0
    interrupted_events_trimmed: int = 0
    files_attached: int = 0
    files_as_text: int = 0
    files_left_out: int = 0


class VerificationSummaryReport(BaseModel):

    """

    Public read-back parity result verifying every converted target session.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    verified: bool
    expected_user_turns: int
    actual_user_turns: int
    expected_assistant_turns: int
    actual_assistant_turns: int
    expected_tool_exchanges: int
    actual_tool_exchanges: int
    expected_rehitch_events: int
    actual_rehitch_events: int
    warnings: tuple[str, ...] = ()


class EarlierCopyReport(BaseModel):

    """

    What `--replace` did with the copy an earlier transfer made.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    state: Literal["replaced", "planned", "kept", "none"]
    session_id: str | None = None
    backup_path: str | None = None
    note: str | None = None


class TransferReport(BaseModel):

    """

    Public facade report detailing a completed or dry-run cross-harness transfer.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_session_id: str
    source_harness: HarnessId
    target_harness: HarnessId
    target_session_id: str
    target_path: str
    sidecar_paths: tuple[str, ...] = ()
    archive_path: str | None = None
    effective_cwd: str | None = None
    resume_command: str
    dry_run: bool
    estimated_tokens: int
    counts: TransferCountsReport
    verification: VerificationSummaryReport
    earlier_copy: EarlierCopyReport | None = None


class StoredFileReport(BaseModel):

    """

    One backup or archive in Rehitch's own folder.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["backup", "archive"]
    path: str
    byte_size: int
    made_at: str


class CleanReport(BaseModel):

    """

    Files that `rehitch clean` deletes, or would delete, and files it keeps.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    removable: tuple[StoredFileReport, ...] = ()
    kept: tuple[StoredFileReport, ...] = ()
    deleted: bool = False
    notes: tuple[str, ...] = ()


class SkillActionReport(BaseModel):

    """

    Outcome recorded for one harness root during `rehitch init`.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    harness: HarnessId
    path: str
    status: str


class SkillInitReport(BaseModel):

    """

    Summary of `/rehitch` skill installations or uninstalls across local harnesses.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    dry_run: bool
    uninstall: bool
    actions: tuple[SkillActionReport, ...]


class GitContextReport(BaseModel):

    """

    Sanitized repository identity embedded in a portable `.rehitch` archive manifest.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    remote_url: str | None = None
    branch: str | None = None
    head_commit: str | None = None
    repo_name: str | None = None


class BundleInspectReport(BaseModel):

    """

    Public inspection summary read from a portable `.rehitch` archive manifest.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    bundle_path: str
    schema_version: str
    mode: str
    source_harness: HarnessId
    source_session_id: str
    source_os: str
    source_cwd: str | None = None
    title: str | None = None
    primary_model: str | None = None
    exported_at: str
    rehitch_version: str
    git: GitContextReport | None = None
    includes_native: bool
    includes_memories: bool
    includes_opaque_signatures: bool
    entry_count: int
    total_payload_bytes: int


class ExportReport(BaseModel):

    """

    Public facade report detailing a completed or dry-run portable `.rehitch` export.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    bundle_path: str
    mode: str
    source_harness: HarnessId
    source_session_id: str
    source_cwd: str | None = None
    git: GitContextReport | None = None
    includes_native: bool
    includes_memories: bool
    includes_opaque_signatures: bool
    entry_count: int
    byte_size: int
    bundle_sha256: str
    dry_run: bool
    estimated_tokens: int
    counts: TransferCountsReport
    secrets_found: dict[str, int] = Field(default_factory=dict)
    secrets_redacted: bool = False
    unclear_strings: int = 0


class ImportReport(BaseModel):

    """

    Public facade report detailing a completed or dry-run portable `.rehitch` import.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    bundle_path: str
    applied_mode: str
    source_harness: HarnessId
    source_session_id: str
    source_os: str
    source_cwd: str | None = None
    target_harness: HarnessId
    target_session_id: str
    target_path: str
    sidecar_paths: tuple[str, ...] = ()
    archive_path: str | None = None
    effective_cwd: str | None = None
    cwd_remapped: bool = False
    git: GitContextReport | None = None
    resume_command: str
    dry_run: bool
    estimated_tokens: int
    counts: TransferCountsReport
    verification: VerificationSummaryReport

