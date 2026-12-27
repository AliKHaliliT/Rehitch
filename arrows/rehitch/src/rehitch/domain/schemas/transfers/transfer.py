from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from rehitch.core.config import FileKind
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.text import EncodableText


class TurnRange(BaseModel):

    """

    Turns to keep of a session, counted from one, with an open end where `last` is unset.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    first: int = Field(default=1, ge=1)
    last: int | None = Field(default=None, ge=1)

    def label(self) -> str:

        """

        Write the range as the command line takes it.


        Parameters
        ----------
        None.


        Returns
        -------
        label : str
            Text such as `10-20` or `10-`.


        Raises
        ------
        None.

        """

        return f"{self.first}-{self.last or ''}"


class TransferOptions(BaseModel):

    """

    Explicit user and runtime options governing one cross-harness conversion.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    target_harness: HarnessId
    cwd_override: str | None = None
    dry_run: bool = False
    exclude_current_turn: bool = False
    sync_memories: bool = False
    max_tokens: int | None = None
    output_bundle_path: str | None = None
    allow_untested_cli: bool = False
    include_reasoning: bool | None = None
    files: tuple[FileKind, ...] | None = None
    turns: TurnRange | None = None
    replace: bool = False


class TransformationCounts(BaseModel):

    """

    Deterministic accounting of normalized, carried, trimmed, and omitted items.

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


class WrittenTarget(BaseModel):

    """

    Primary target store artifact and sidecars created by a harness writer.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    target_harness: HarnessId
    target_session_id: str
    primary_path: str
    sidecar_paths: tuple[str, ...] = ()
    resume_command: str
    # Old and new ID of every conversation whose mentions a writer rewrote, so a read-back can expect the new ones.
    renamed_ids: dict[str, str] = Field(default_factory=dict)


class VerificationReport(BaseModel):

    """

    Post-write structural parity audit produced by reading back the written target.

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
    warnings: tuple[EncodableText, ...] = ()


class EarlierCopy(BaseModel):

    """

    What became of the copy an earlier transfer of the same session made.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    state: Literal["replaced", "planned", "kept", "none"]
    session_id: str | None = None
    backup_path: str | None = None
    note: EncodableText | None = None


class TransferOutcome(BaseModel):

    """

    Complete domain result returned after planning or committing one transfer.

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
    counts: TransformationCounts
    verification: VerificationReport
    fingerprint: str = ""
    earlier_copy: EarlierCopy | None = None
