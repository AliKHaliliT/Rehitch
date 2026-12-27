from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from rehitch.core.config import FileKind
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.text import EncodableText, NativePath
from rehitch.domain.schemas.transfers import TransformationCounts, TurnRange, VerificationReport

MANIFEST_ENTRY_NAME = "manifest.json"
CANONICAL_ENTRY_NAME = "canonical.json"

BundleMode = Literal["hybrid", "canonical"]
ExportFormat = Literal["rehitch", "markdown", "atif"]
ImportMode = Literal["auto", "native", "canonical"]
SourceOsId = Literal["linux", "darwin", "nt", "unknown"]
BundleEntryRole = Literal["canonical", "native_primary", "native_sidecar", "memory", "artifact"]


def serialize_canonical_session(session: CanonicalSession) -> bytes:

    """

    Serialize `session` into deterministic UTF-8 JSON bytes stored at `canonical.json`.


    Parameters
    ----------
    session : CanonicalSession
        Canonical session timeline prepared for portable bundle storage.


    Returns
    -------
    payload : bytes
        UTF-8 encoded JSON bytes representing `session`.


    Raises
    ------
    None.

    """

    return session.model_dump_json(indent=2).encode("utf-8")


class GitContextHint(BaseModel):

    """

    Sanitized repository identity captured at export time to guide workspace mapping on another machine.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    remote_url: EncodableText | None = None
    branch: EncodableText | None = None
    head_commit: EncodableText | None = None
    repo_name: EncodableText | None = None


class BundleEntryDigest(BaseModel):

    """

    Integrity digest and role metadata recorded for one member inside a portable `.rehitch` archive.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    arcname: NativePath
    sha256: EncodableText
    byte_size: int = Field(ge=0)
    role: BundleEntryRole
    sidecar_kind: EncodableText | None = None
    relpath: NativePath | None = None


class BundleManifest(BaseModel):

    """

    Top-level self-describing manifest stored at `manifest.json` inside every `.rehitch` archive.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal["1"] = "1"
    mode: BundleMode
    source_harness: HarnessId
    source_session_id: EncodableText
    source_os: SourceOsId = "unknown"
    source_cwd: NativePath | None = None
    title: EncodableText | None = None
    primary_model: EncodableText | None = None
    exported_at: EncodableText
    rehitch_version: EncodableText
    git: GitContextHint | None = None
    includes_native: bool
    includes_memories: bool
    includes_opaque_signatures: bool
    entries: tuple[BundleEntryDigest, ...] = ()


class NativePayloadFile(BaseModel):

    """

    One raw native session file or sidecar carried inside a hybrid portable bundle.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    arcname: str
    role: Literal["native_primary", "native_sidecar", "memory", "artifact"]
    sidecar_kind: str
    relpath: str | None = None
    data: bytes


class NativeSessionPackage(BaseModel):

    """

    Complete harness-native file set captured for bare same-harness cross-machine restoration.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    harness: HarnessId
    session_id: str
    source_cwd: str | None = None
    files: tuple[NativePayloadFile, ...] = ()
    # The main session answers for itself. Its subagents are only summarized there, without their signatures.
    children_hold_signatures: bool = False


class ExportOptions(BaseModel):

    """

    Explicit user and runtime options governing portable `.rehitch` archive export.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    output_path: str
    include_native: bool = True
    include_memories: bool = True
    exclude_current_turn: bool = False
    dry_run: bool = False
    overwrite: bool = False
    redact: bool = False
    turns: TurnRange | None = None
    format: ExportFormat = "rehitch"
    shorten: bool = False


class ImportOptions(BaseModel):

    """

    Explicit user and runtime options governing portable `.rehitch` archive import.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    bundle_path: str
    target_harness: HarnessId | None = None
    cwd_override: str | None = None
    create_cwd: bool = False
    mode: ImportMode = "auto"
    preserve_session_id: bool = False
    sync_memories: bool = False
    dry_run: bool = False
    max_tokens: int | None = None
    output_bundle_path: str | None = None
    allow_untested_cli: bool = False
    include_reasoning: bool | None = None
    files: tuple[FileKind, ...] | None = None


class ExportOutcome(BaseModel):

    """

    Domain outcome returned after planning or writing a portable `.rehitch` archive.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    bundle_path: str
    mode: BundleMode | Literal["markdown", "atif"]
    source_harness: HarnessId
    source_session_id: str
    source_cwd: str | None = None
    git: GitContextHint | None = None
    includes_native: bool
    includes_memories: bool
    includes_opaque_signatures: bool
    entry_count: int
    byte_size: int
    bundle_sha256: str
    dry_run: bool
    estimated_tokens: int
    counts: TransformationCounts
    secrets_found: dict[str, int] = Field(default_factory=dict)
    secrets_redacted: bool = False
    unclear_strings: int = 0


class ImportOutcome(BaseModel):

    """

    Domain outcome returned after planning or committing a portable `.rehitch` import.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    bundle_path: str
    applied_mode: Literal["native", "canonical"]
    source_harness: HarnessId
    source_session_id: str
    source_os: SourceOsId
    source_cwd: str | None = None
    target_harness: HarnessId
    target_session_id: str
    target_path: str
    sidecar_paths: tuple[str, ...] = ()
    archive_path: str | None = None
    effective_cwd: str | None = None
    cwd_remapped: bool = False
    git: GitContextHint | None = None
    resume_command: str
    dry_run: bool
    estimated_tokens: int
    counts: TransformationCounts
    verification: VerificationReport
