import uuid
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import write_jsonl_atomic
from rehitch.adapters.harnesses.codex.memory_io import sync_codex_memory_file
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget
from rehitch.services.formatting import encode_tool_name, format_origin_block, format_rehitch_event


def _ms_rfc3339(ts: str | None = None) -> str:
    if ts:
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(UTC)
            return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        except ValueError:
            pass
    return datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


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
        self.current_model = session.primary_model or "gpt-5.3-codex"
        self.current_effort = session.reasoning_effort or "medium"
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
            "model_provider": self.session.primary_provider or "openai",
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
        text = f"{prefix}\n\n{ev.text}" if prefix and ev.text else (prefix or ev.text)
        self.records.append(
            {
                "timestamp": ts,
                "type": "event_msg",
                "payload": {"type": "user_message", "message": text},
            }
        )
        self.records.append(
            {
                "timestamp": ts,
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": text}],
                },
            }
        )

    def emit_assistant_message(self, ev: AssistantMessageEvent) -> None:
        ts = _ms_rfc3339(ev.timestamp)
        if ev.model and ev.model != self.current_model:
            self.current_model = ev.model
            self.emit_turn_context(ts)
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
        out_text = f"{meta_line}\n{ev.output_text}" if meta_line else ev.output_text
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
                    "output": out_text,
                    "is_error": ev.is_error,
                },
            }
        )

    def emit_compaction(self, ev: CompactionEvent) -> None:
        body = ev.summary_text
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
        if not isinstance(content, list) or not content or not isinstance(content[0], dict):
            return False
        content[0]["text"] = f"{content[0]['text']}\n\n{payload}"
        if idx > 0 and self.records[idx - 1].get("type") == "event_msg":
            ep = self.records[idx - 1].get("payload")
            if isinstance(ep, dict) and isinstance(ep.get("message"), str):
                ep["message"] = content[0]["text"]
        return True

    def flush_remaining_inline(self) -> None:
        if not self.inline_buffer:
            return
        payload = self._consume_prefix()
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
        Window-fitted canonical timeline ready for Codex emission.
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
    written : WrittenTarget
        Rollout file path, sidecars, UUIDv4 target ID, and `codex resume` command.


    Raises
    ------
    None.

    """

    target_session_id = str(uuid.uuid4())
    now = datetime.now(UTC)
    started_at = _ms_rfc3339(session.started_at)
    effective_cwd = options.cwd_override or session.cwd or str(Path.cwd())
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
