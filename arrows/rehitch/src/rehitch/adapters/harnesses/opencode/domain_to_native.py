import json
import uuid
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field

from rehitch.core.json_text import load_json
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.provenance import OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.formatting import encode_tool_name, format_origin_block, format_rehitch_event
from rehitch.services.formatting import choose_title


class _OpenCodeLocation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    directory: str


class _OpenCodeTokenCache(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    read: int = 0
    write: int = 0


class _OpenCodeTokens(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    input: int = 0
    output: int = 0
    reasoning: int = 0
    cache: _OpenCodeTokenCache = _OpenCodeTokenCache()


class _OpenCodeTimeSpan(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    created: int
    updated: int


class _OpenCodeSessionInfo(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(min_length=1)
    # OpenCode requires a project and files the session under the project of the import folder instead.
    projectID: str = "global"
    cost: float = 0
    tokens: _OpenCodeTokens = _OpenCodeTokens()
    title: str
    location: _OpenCodeLocation
    time: _OpenCodeTimeSpan


class _OpenCodeTransferBundle(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    info: _OpenCodeSessionInfo
    messages: list[dict[str, object]]


def _to_epoch_ms(timestamp: str | None, fallback_ms: int) -> int:
    if not timestamp:
        return fallback_ms
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return int(parsed.timestamp() * 1000)
    except ValueError:
        return fallback_ms


def _parse_args_dict(arguments_json: str) -> dict[str, object]:
    try:
        loaded = load_json(arguments_json)
        return loaded if isinstance(loaded, dict) else {"raw_input": arguments_json}
    except json.JSONDecodeError:
        return {"raw_input": arguments_json}


def _initial_model(session: CanonicalSession) -> str:
    if session.primary_model:
        return session.primary_model
    for ev in session.events:
        if isinstance(ev, AssistantMessageEvent) and ev.model:
            return ev.model
    return "opencode-default"


class _OpenCodeWriterState:
    def __init__(
        self,
        session: CanonicalSession,
        origin: OriginStamp,
        effective_cwd: str,
    ) -> None:
        self.base_ms = _to_epoch_ms(session.started_at, int(datetime.now(UTC).timestamp() * 1000))
        self.tick = 0
        self.origin_block = format_origin_block(origin, "opencode")
        self.origin_emitted = False
        self.inline_buffer: list[str] = []
        self.messages: list[dict[str, object]] = []
        self.current_model = _initial_model(session)
        self.current_provider = session.primary_provider or "opencode"
        self.current_agent = "build"
        self.current_cwd = effective_cwd
        self.pending_parts: list[dict[str, object]] = []
        self.pending_model: str | None = None
        self.pending_provider: str | None = None

    def _next_id(self) -> str:
        idx = len(self.messages)
        return f"msg_{idx:08x}{uuid.uuid4().hex[:8]}"

    def _next_clock(self, timestamp: str | None) -> int:
        ms = _to_epoch_ms(timestamp, self.base_ms + self.tick * 1000)
        self.tick += 1
        return ms

    def _consume_prefix(self) -> list[str]:
        parts: list[str] = []
        if not self.origin_emitted:
            parts.append(self.origin_block)
            self.origin_emitted = True
        if self.inline_buffer:
            parts.extend(self.inline_buffer)
            self.inline_buffer.clear()
        return parts

    def _flush_inline_to_pending(self, timestamp: str | None) -> None:
        if not self.inline_buffer:
            return
        prefix = self._consume_prefix()
        if not prefix:
            return
        self._next_clock(timestamp)
        self.pending_parts.append({"type": "text", "text": "\n\n".join(prefix)})

    def _flush_assistant_parts(self, timestamp: str | None = None) -> None:
        if not self.pending_parts:
            return
        ts_ms = self._next_clock(timestamp)
        self.messages.append(
            {
                "id": self._next_id(),
                "type": "assistant",
                "time": {"created": ts_ms, "completed": ts_ms},
                "model": {
                    "id": self.pending_model or self.current_model,
                    "providerID": self.pending_provider or self.current_provider,
                },
                "agent": self.current_agent,
                "content": list(self.pending_parts),
            }
        )
        self.pending_parts.clear()
        self.pending_model = None
        self.pending_provider = None

    def emit_user(self, ev: UserMessageEvent) -> None:
        self._flush_assistant_parts(ev.timestamp)
        prefix = self._consume_prefix()
        full_text = "\n\n".join([*prefix, ev.text]) if prefix else ev.text
        ts_ms = self._next_clock(ev.timestamp)
        msg: dict[str, object] = {
            "id": self._next_id(),
            "type": "user",
            "time": {"created": ts_ms},
            "text": full_text,
        }
        if ev.attachments:
            msg["files"] = [
                {
                    "data": att.base64_data,
                    "mime": att.mime_type,
                    "source": {"type": "inline"},
                    **({"name": att.filename} if att.filename else {}),
                }
                for att in ev.attachments
            ]
        self.messages.append(msg)

    def emit_assistant(self, ev: AssistantMessageEvent) -> None:
        prefix = self._consume_prefix()
        full_text = "\n\n".join([*prefix, ev.text]) if prefix else ev.text
        if ev.provider:
            self.current_provider = ev.provider
            self.pending_provider = ev.provider
        self.pending_parts.append({"type": "text", "text": full_text})
        self._flush_assistant_parts(ev.timestamp)

    def emit_reasoning(self, ev: ReasoningSummaryEvent) -> None:
        if not ev.summary_text:
            return
        self._flush_inline_to_pending(ev.timestamp)
        ts_ms = self._next_clock(ev.timestamp)
        self.pending_parts.append(
            {"type": "reasoning", "text": ev.summary_text, "time": {"created": ts_ms, "completed": ts_ms}}
        )

    def emit_tool(self, ev: ToolExchangeEvent) -> None:
        self._flush_inline_to_pending(ev.timestamp)
        encoded_name, meta_header = encode_tool_name(ev.source_harness, ev.tool_name, "opencode")
        args_dict = _parse_args_dict(ev.arguments_json)
        out_body = f"{meta_header}\n{ev.output_text}" if meta_header else ev.output_text
        created_ms = self._next_clock(ev.timestamp)
        done_ms = self._next_clock(ev.completed_at or ev.timestamp)
        file_blocks: list[dict[str, object]] = [
            {
                "type": "file",
                "uri": f"data:{att.mime_type};base64,{att.base64_data}",
                "mime": att.mime_type,
                **({"name": att.filename} if att.filename else {}),
            }
            for att in ev.output_attachments
        ]
        if ev.is_error:
            tool_state: dict[str, object] = {
                "status": "error",
                "input": args_dict,
                "error": {"type": "ToolError", "message": out_body or "Tool execution failed"},
            }
            if file_blocks:
                tool_state["content"] = file_blocks
        else:
            content_blocks: list[dict[str, object]] = [{"type": "text", "text": out_body}, *file_blocks]
            tool_state = {"status": "completed", "input": args_dict, "content": content_blocks}
        self.pending_parts.append(
            {
                "type": "tool",
                "id": ev.call_id,
                "name": encoded_name,
                "time": {"created": created_ms, "completed": done_ms},
                "state": tool_state,
            }
        )

    def emit_state_switch(self, ev: StateSwitchEvent) -> None:
        self._flush_assistant_parts(ev.timestamp)
        ts_ms = self._next_clock(ev.timestamp)
        if ev.switch_type == "model":
            msg: dict[str, object] = {
                "id": self._next_id(),
                "type": "model-switched",
                "time": {"created": ts_ms},
                "model": {"id": ev.new_value, "providerID": self.current_provider},
            }
            if ev.previous_value:
                msg["previous"] = {"id": ev.previous_value, "providerID": self.current_provider}
            self.current_model = ev.new_value
            self.messages.append(msg)
        elif ev.switch_type == "agent_mode":
            msg = {
                "id": self._next_id(),
                "type": "agent-switched",
                "time": {"created": ts_ms},
                "agent": ev.new_value,
            }
            if ev.previous_value:
                msg["previous"] = ev.previous_value
            self.current_agent = ev.new_value
            self.messages.append(msg)
        elif ev.switch_type == "cwd":
            msg = {
                "id": self._next_id(),
                "type": "location-switched",
                "time": {"created": ts_ms},
                "location": {"directory": ev.new_value},
            }
            if ev.previous_value:
                msg["previous"] = {"location": {"directory": ev.previous_value}}
            self.current_cwd = ev.new_value
            self.messages.append(msg)
        else:
            self.inline_buffer.append(format_rehitch_event(ev))

    def emit_compaction(self, ev: CompactionEvent) -> None:
        self._flush_assistant_parts(ev.timestamp)
        ts_ms = self._next_clock(ev.timestamp)
        summary = ev.summary_text
        if ev.archive_path and ev.archive_path not in summary:
            summary = f"{summary}\n\nArchive: {ev.archive_path}" if summary else f"Archive: {ev.archive_path}"
        self.messages.append(
            {
                "id": self._next_id(),
                "type": "compaction",
                "status": "completed",
                "reason": "auto" if ev.auto else "manual",
                "time": {"created": ts_ms},
                "model": {"id": self.current_model, "providerID": self.current_provider},
                "summary": summary,
                **({"metadata": {"recent": ev.recent_context}} if ev.recent_context else {}),
            }
        )

    def emit_event(self, ev: TimelineEvent) -> None:
        if isinstance(ev, UserMessageEvent):
            self.emit_user(ev)
        elif isinstance(ev, AssistantMessageEvent):
            self.emit_assistant(ev)
        elif isinstance(ev, ReasoningSummaryEvent):
            self.emit_reasoning(ev)
        elif isinstance(ev, ToolExchangeEvent):
            self.emit_tool(ev)
        elif isinstance(ev, StateSwitchEvent):
            self.emit_state_switch(ev)
        elif isinstance(ev, CompactionEvent):
            self.emit_compaction(ev)
        else:
            self.inline_buffer.append(format_rehitch_event(ev))

    def flush_all(self) -> None:
        self._flush_assistant_parts()
        if not self.inline_buffer:
            return
        suffix = "\n\n".join(self._consume_prefix())
        for msg in reversed(self.messages):
            if msg.get("type") == "user" and isinstance(msg.get("text"), str):
                msg["text"] = f"{msg['text']}\n\n{suffix}" if msg["text"] else suffix
                return
            raw_content = msg.get("content")
            if msg.get("type") == "assistant" and isinstance(raw_content, list):
                for block in reversed(raw_content):
                    if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                        block["text"] = f"{block['text']}\n\n{suffix}" if block["text"] else suffix
                        return


def serialize_opencode_bundle(
    session: CanonicalSession,
    origin: OriginStamp,
    target_session_id: str,
    effective_cwd: str,
) -> bytes:

    """

    Serialize a canonical session into a schema-validated OpenCode 2.x `SessionTransfer.Data` JSON bundle.


    Parameters
    ----------
    session : CanonicalSession
        Window-fitted canonical session ready for OpenCode native emission.
    origin : OriginStamp
        Current transfer provenance metadata attached to the first prompt.
    target_session_id : str
        Fresh `ses_...` OpenCode session identifier.
    effective_cwd : str
        Normalized target workspace directory recorded in session `info.location`.


    Returns
    -------
    payload : bytes
        UTF-8 formatted and validated OpenCode 2.x JSON bundle bytes.


    Raises
    ------
    None.

    """

    writer = _OpenCodeWriterState(session=session, origin=origin, effective_cwd=effective_cwd)
    for ev in session.events:
        writer.emit_event(ev)
    writer.flush_all()

    created_ms = _to_epoch_ms(session.started_at, writer.base_ms)
    updated_ms = _to_epoch_ms(session.updated_at, created_ms + writer.tick * 1000)
    validated = _OpenCodeTransferBundle(
        info=_OpenCodeSessionInfo(
            id=target_session_id,
            title=choose_title(session, origin.source_harness),
            location=_OpenCodeLocation(directory=effective_cwd),
            time=_OpenCodeTimeSpan(created=created_ms, updated=updated_ms),
        ),
        messages=writer.messages,
    )
    # Only a path can still hold a lone surrogate, and in JSON the replacement is its exact escape.
    return (json.dumps(validated.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n").encode(
        "utf-8", "backslashreplace"
    )
