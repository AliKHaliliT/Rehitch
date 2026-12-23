from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId, ProvenanceRef
from rehitch.domain.schemas.text import EncodableJson, EncodableText


class MediaAttachment(BaseModel):

    """

    Inline binary media payload attached to a message or tool output.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    mime_type: EncodableText
    base64_data: EncodableText
    filename: EncodableText | None = None


class UserMessageEvent(BaseModel):

    """

    Prompt submitted by the user within a conversation turn.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["user_message"] = "user_message"
    text: EncodableText
    attachments: tuple[MediaAttachment, ...] = ()
    timestamp: EncodableText | None = None
    turn_index: int
    provenance: ProvenanceRef


class AssistantMessageEvent(BaseModel):

    """

    Assistant response text generated within a conversation turn.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["assistant_message"] = "assistant_message"
    text: EncodableText
    model: EncodableText | None = None
    provider: EncodableText | None = None
    reasoning_effort: EncodableText | None = None
    timestamp: EncodableText | None = None
    turn_index: int
    provenance: ProvenanceRef


class ReasoningSummaryEvent(BaseModel):

    """

    Human-readable reasoning trace separated from opaque cryptographic signatures.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["reasoning_summary"] = "reasoning_summary"
    summary_text: EncodableText
    opaque_signature_omitted: bool = True
    model: EncodableText | None = None
    timestamp: EncodableText | None = None
    turn_index: int
    provenance: ProvenanceRef


class ToolExchangeEvent(BaseModel):

    """

    Paired native tool invocation and its captured output from the source harness.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["tool_exchange"] = "tool_exchange"
    call_id: EncodableText
    tool_name: EncodableText
    source_harness: HarnessId
    arguments_json: EncodableJson
    output_text: EncodableText
    output_attachments: tuple[MediaAttachment, ...] = ()
    is_error: bool = False
    timestamp: EncodableText | None = None
    completed_at: EncodableText | None = None
    turn_index: int
    provenance: ProvenanceRef


class StateSwitchEvent(BaseModel):

    """

    Mid-session change in model, reasoning effort, agent mode, or workspace path.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["state_switch"] = "state_switch"
    switch_type: Literal["model", "reasoning_effort", "agent_mode", "cwd"]
    previous_value: EncodableText | None = None
    new_value: EncodableText
    timestamp: EncodableText | None = None
    turn_index: int
    provenance: ProvenanceRef


class SubagentStepSummary(BaseModel):

    """

    One summarized tool invocation executed inside a child agent run.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    tool_name: EncodableText
    arguments_preview: EncodableText
    output_preview: EncodableText
    is_error: bool = False


class SubagentRunEvent(BaseModel):

    """

    Summary of a delegated subagent execution linked to a parent conversation turn.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["subagent_run"] = "subagent_run"
    subagent_id: EncodableText
    role_or_name: EncodableText
    model: EncodableText | None = None
    reasoning_effort: EncodableText | None = None
    prompt: EncodableText
    status: Literal["completed", "failed", "killed", "interrupted"]
    tool_steps: tuple[SubagentStepSummary, ...] = ()
    final_output: EncodableText
    timestamp: EncodableText | None = None
    completed_at: EncodableText | None = None
    turn_index: int
    provenance: ProvenanceRef


class CompactionEvent(BaseModel):

    """

    Checkpoint replacing older turns while referencing any full offline archive.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["compaction"] = "compaction"
    summary_text: EncodableText
    recent_context: EncodableText = ""
    archive_path: EncodableText | None = None
    auto: bool = True
    timestamp: EncodableText | None = None
    turn_index: int
    provenance: ProvenanceRef


class InterruptedTurnEvent(BaseModel):

    """

    Explicit marker emitted when an unsettled trailing turn is trimmed before handoff.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["interrupted_turn"] = "interrupted_turn"
    reason: Literal[
        "incomplete_tool_call",
        "dangling_user_prompt",
        "streaming_cutoff",
        "excluded_rehitch_turn",
    ]
    discarded_event_count: int
    partial_tool_name: EncodableText | None = None
    partial_user_preview: EncodableText | None = None
    timestamp: EncodableText | None = None
    turn_index: int
    provenance: ProvenanceRef


TimelineEvent = Annotated[
    UserMessageEvent
    | AssistantMessageEvent
    | ReasoningSummaryEvent
    | ToolExchangeEvent
    | StateSwitchEvent
    | SubagentRunEvent
    | ArtifactSnapshotEvent
    | MemorySnapshotEvent
    | CompactionEvent
    | InterruptedTurnEvent,
    Field(discriminator="kind"),
]
