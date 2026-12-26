import uuid
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import write_jsonl_atomic
from rehitch.adapters.harnesses.codex.memory_io import sync_codex_memory_file
from rehitch.adapters.harnesses.codex.native_to_domain import REQUEST_HEADING
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    MediaAttachment,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.text import replace_lone_surrogates
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget
from rehitch.services.formatting import encode_tool_name, format_origin_block, format_rehitch_event

_TOOL_ERROR_MARKER = "[rehitch-tool-error]"


def _ms_rfc3339(ts: str | None = None) -> str:
    if ts:
        try:
            dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        except ValueError:
            pass
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _file_block(att: MediaAttachment) -> dict[str, object]:
    kind = "audio" if att.mime_type.lower().startswith("audio/") else "image"
    return {
        "type": f"input_{kind}",
        f"{kind}_url": f"data:{att.mime_type};base64,{att.base64_data}",
    }


def _derive_initial_model(session: CanonicalSession) -> str:
    if session.primary_model:
        return session.primary_model
    for ev in session.events:
        if isinstance(ev, AssistantMessageEvent) and ev.model:
            return ev.model
    return "gpt-5.3-codex"


def _derive_initial_effort(session: CanonicalSession) -> str:
    if session.reasoning_effort:
        return session.reasoning_effort
    for ev in session.events:
        if isinstance(ev, AssistantMessageEvent) and ev.reasoning_effort:
            return ev.reasoning_effort
    return "medium"


class _CodexWriterState:
    def __init__(
        self,
        session: CanonicalSession,
        target_session_id: str,
        effective_cwd: str,
        origin: OriginStamp,
    ) -> None:
        self.session = session
        self.target_session_id = target_session_id
        self.effective_cwd = effective_cwd
        self.origin_block = format_origin_block(origin, "codex")
        self.current_model = _derive_initial_model(session)
        self.current_effort = _derive_initial_effort(session)
        self.records: list[dict[str, object]] = []
        self.inline_buffer: list[str] = []
        self.origin_emitted = False

    def emit_header(self, started_at: str) -> None:
        meta_payload: dict[str, object] = {
            "session_id": self.target_session_id,
            "id": self.target_session_id,
            "timestamp": started_at,
            "cwd": self.effective_cwd,
            "originator": "rehitch",
            "cli_version": "0.144.4",
            "source": "cli",
            "model_provider": "openai",
            "history_mode": "legacy",
        }
        if self.session.git_branch:
            meta_payload["git"] = {"branch": self.session.git_branch}
        self.records.append(
            {
                "timestamp": started_at,
                "type": "session_meta",
                "payload": meta_payload,
            }
        )
        self.records.append(
            {
                "timestamp": started_at,
                "type": "turn_context",
                "payload": {
                    "cwd": self.effective_cwd,
                    "model": self.current_model,
                    "effort": self.current_effort,
                },
            }
        )

    def _consume_prefix(self) -> str:
        blocks: list[str] = []
        if not self.origin_emitted:
            blocks.append(self.origin_block)
            self.origin_emitted = True
        if self.inline_buffer:
            blocks.extend(self.inline_buffer)
            self.inline_buffer.clear()
        return "\n\n".join(blocks)

    def emit_user_message(self, ev: UserMessageEvent) -> None:
        ts = _ms_rfc3339(ev.timestamp)
        prefix = self._consume_prefix()
        text = f"{prefix}\n\n{REQUEST_HEADING}\n{ev.text}" if prefix and ev.text else (prefix or ev.text)
        if text:
            self.records.append(
                {
                    "timestamp": ts,
                    "type": "event_msg",
                    "payload": {"type": "user_message", "message": text},
                }
            )
        content_blocks: list[dict[str, object]] = []
        if text:
            content_blocks.append({"type": "input_text", "text": text})
        content_blocks.extend(_file_block(att) for att in ev.attachments)
        if not content_blocks:
            content_blocks.append({"type": "input_text", "text": ""})
        self.records.append(
            {
                "timestamp": ts,
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": content_blocks,
                },
            }
        )

    def emit_assistant_message(self, ev: AssistantMessageEvent) -> None:
        ts = _ms_rfc3339(ev.timestamp)
        prefix = self._consume_prefix()
        text = f"{prefix}\n\n{ev.text}" if prefix and ev.text else (prefix or ev.text)
        self.records.append(
            {
                "timestamp": ts,
                "type": "event_msg",
                "payload": {"type": "agent_message", "message": text},
            }
        )
        self.records.append(
            {
                "timestamp": ts,
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": text}],
                },
            }
        )

    def emit_turn_context(self, ts: str) -> None:
        self.records.append(
            {
                "timestamp": ts,
                "type": "turn_context",
                "payload": {
                    "cwd": self.effective_cwd,
                    "model": self.current_model,
                    "effort": self.current_effort,
                },
            }
        )

    def emit_tool_exchange(self, ev: ToolExchangeEvent) -> None:
        emitted_name, meta_line = encode_tool_name(ev.source_harness, ev.tool_name, "codex")
        out_parts: list[str] = []
        if meta_line:
            out_parts.append(meta_line)
        if ev.is_error:
            out_parts.append(_TOOL_ERROR_MARKER)
        if ev.output_text:
            out_parts.append(ev.output_text)
        out_text = "\n".join(out_parts)
        output_payload: object = (
            [{"type": "input_text", "text": out_text}, *(_file_block(a) for a in ev.output_attachments)]
            if ev.output_attachments
            else out_text
        )
        self.records.append(
            {
                "timestamp": _ms_rfc3339(ev.timestamp),
                "type": "response_item",
                "payload": {
                    "type": "function_call",
                    "call_id": ev.call_id,
                    "name": emitted_name,
                    "arguments": ev.arguments_json,
                },
            }
        )
        self.records.append(
            {
                "timestamp": _ms_rfc3339(ev.completed_at or ev.timestamp),
                "type": "response_item",
                "payload": {
                    "type": "function_call_output",
                    "call_id": ev.call_id,
                    "output": output_payload,
                },
            }
        )

    def emit_compaction(self, ev: CompactionEvent) -> None:
        body_parts: list[str] = []
        if ev.summary_text:
            body_parts.append(ev.summary_text)
        if ev.recent_context:
            body_parts.append(ev.recent_context)
        body = "\n\n".join(body_parts)
        if ev.archive_path and ev.archive_path not in body:
            body = f"{body}\n\nArchive: {ev.archive_path}" if body else f"Archive: {ev.archive_path}"
        self.records.append(
            {
                "timestamp": _ms_rfc3339(ev.timestamp),
                "type": "compacted",
                "payload": {"message": body},
            }
        )

    def _append_inline_to_record(self, idx: int, payload: str) -> bool:
        rec = self.records[idx]
        if rec.get("type") != "response_item":
            return False
        rp = rec.get("payload")
        if not isinstance(rp, dict) or rp.get("type") != "message":
            return False
        content = rp.get("content")
        if not isinstance(content, list) or not content:
            return False
        for block in content:
            if isinstance(block, dict) and isinstance(block.get("text"), str):
                block["text"] = f"{block['text']}\n\n{payload}" if block["text"] else payload
                if idx > 0 and self.records[idx - 1].get("type") == "event_msg":
                    ep = self.records[idx - 1].get("payload")
                    if isinstance(ep, dict) and isinstance(ep.get("message"), str):
                        ep["message"] = block["text"]
                return True
        content.insert(0, {"type": "input_text", "text": payload})
        return True

    def flush_remaining_inline(self) -> None:
        if not self.inline_buffer and self.origin_emitted:
            return
        payload = self._consume_prefix()
        if not payload:
            return
        for idx in range(len(self.records) - 1, -1, -1):
            if self._append_inline_to_record(idx, payload):
                return

    def _emit_state_switch(self, ev: StateSwitchEvent) -> None:
        self.inline_buffer.append(format_rehitch_event(ev))
        if ev.switch_type == "model":
            self.current_model = ev.new_value
            self.emit_turn_context(_ms_rfc3339(ev.timestamp))
        elif ev.switch_type == "reasoning_effort":
            self.current_effort = ev.new_value
            self.emit_turn_context(_ms_rfc3339(ev.timestamp))

    def emit_event(self, ev: TimelineEvent, memories: list[MemorySnapshotEvent]) -> None:
        if isinstance(ev, MemorySnapshotEvent):
            memories.append(ev)
            self.inline_buffer.append(format_rehitch_event(ev))
        elif isinstance(ev, UserMessageEvent):
            self.emit_user_message(ev)
        elif isinstance(ev, AssistantMessageEvent):
            self.emit_assistant_message(ev)
        elif isinstance(ev, ToolExchangeEvent):
            self.emit_tool_exchange(ev)
        elif isinstance(ev, CompactionEvent):
            self.emit_compaction(ev)
        elif isinstance(ev, ReasoningSummaryEvent):
            if ev.summary_text:
                self.inline_buffer.append(format_rehitch_event(ev))
        elif isinstance(ev, StateSwitchEvent):
            self._emit_state_switch(ev)
        else:
            self.inline_buffer.append(format_rehitch_event(ev))


def write_codex_session(
    session: CanonicalSession,
    origin: OriginStamp,
    options: TransferOptions,
    codex_home: Path,
    journal: ITransactionJournal,
) -> WrittenTarget:

    """

    Serialize a `CanonicalSession` into a native Codex rollout JSONL file and optional memories.


    Parameters
    ----------
    session : CanonicalSession
        Window-fitted canonical timeline ready for Codex serialization.
    origin : OriginStamp
        Transfer provenance metadata stamped on the initial prompt.
    options : TransferOptions
        Transfer options governing workspace override and memory sync.
    codex_home : Path
        Target Codex root directory (`~/.codex`).
    journal : ITransactionJournal
        Transaction journal performing atomic exclusive JSONL creation and sidecar backup.


    Returns
    -------
    WrittenTarget
        Rollout file path, sidecars, UUIDv4 target ID, and `codex resume` command.


    Raises
    ------
    None.

    """

    target_session_id = str(uuid.uuid4())
    now = datetime.now(UTC)
    started_at = _ms_rfc3339(session.started_at)
    # Codex parses each line with serde_json, which refuses it over a single lone surrogate escape.
    effective_cwd = replace_lone_surrogates(options.cwd_override or session.cwd or str(Path.cwd()))
    rollout_name = f"rollout-{now:%Y-%m-%dT%H-%M-%S}-{target_session_id}.jsonl"
    target_path = codex_home / "sessions" / f"{now:%Y}" / f"{now:%m}" / f"{now:%d}" / rollout_name

    writer = _CodexWriterState(session, target_session_id, effective_cwd, origin)
    writer.emit_header(started_at)
    memories: list[MemorySnapshotEvent] = []

    for ev in session.events:
        writer.emit_event(ev, memories)

    writer.flush_remaining_inline()
    if session.title:
        writer.records.append(
            {
                "timestamp": _ms_rfc3339(session.updated_at),
                "type": "event_msg",
                "payload": {"type": "thread_name_updated", "thread_name": session.title},
            }
        )

    write_jsonl_atomic(target_path, writer.records, journal)
    sidecars: list[str] = []
    if options.sync_memories and memories:
        mem_path = sync_codex_memory_file(
            codex_home,
            effective_cwd,
            origin.source_harness,
            memories,
            journal,
        )
        if mem_path is not None:
            sidecars.append(mem_path)

    return WrittenTarget(
        target_harness="codex",
        target_session_id=target_session_id,
        primary_path=str(target_path),
        sidecar_paths=tuple(sidecars),
        resume_command=f"codex resume {target_session_id}",
    )
