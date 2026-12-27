import hashlib
import json
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import claude_project_slug, write_jsonl_atomic
from rehitch.adapters.harnesses.claude.memory_io import sync_claude_memory_file
from rehitch.adapters.harnesses.claude.todo_plan_io import write_claude_todo_sidecar
from rehitch.core.json_text import load_json
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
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
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget
from rehitch.services.formatting import encode_tool_name, format_origin_block, format_rehitch_event

_CLAUDE_TOOL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_NON_ID_CHAR_RE = re.compile(r"[^A-Za-z0-9_-]")


def _now_ts(fallback: str | None = None) -> str:
    return fallback or datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _file_block(att: MediaAttachment) -> dict[str, object]:
    is_image = att.mime_type.lower().startswith("image/")
    return {
        "type": "image" if is_image else "document",
        **({"title": att.filename} if att.filename and not is_image else {}),
        "source": {
            "type": "base64",
            "media_type": att.mime_type,
            "data": att.base64_data,
        },
    }


def _parse_json_dict(arguments_json: str) -> dict[str, object]:
    try:
        loaded = load_json(arguments_json)
        return loaded if isinstance(loaded, dict) else {"raw_input": arguments_json}
    except json.JSONDecodeError:
        return {"raw_input": arguments_json}


def _sanitize_claude_tool_id(call_id: str) -> str:
    if _CLAUDE_TOOL_ID_RE.match(call_id):
        return call_id
    digest = hashlib.sha256(call_id.encode("utf-8")).hexdigest()[:8]
    cleaned = _NON_ID_CHAR_RE.sub("_", call_id).strip("_") or "call"
    prefix = cleaned[: 64 - len(digest) - 1]
    return f"{prefix}_{digest}"


def _valid_model_name(raw: str | None) -> str | None:
    if raw and not raw.startswith("<"):
        return raw
    return None


def _origin_primary_model(origin: OriginStamp) -> str | None:
    candidate = _valid_model_name(origin.primary_model)
    if candidate:
        return candidate
    for hop in reversed(origin.prior_hops):
        found = _origin_primary_model(hop)
        if found:
            return found
    return None


def _derive_initial_model(session: CanonicalSession, origin: OriginStamp) -> str:
    direct = _valid_model_name(session.primary_model)
    if direct:
        return direct
    for ev in session.events:
        if isinstance(ev, StateSwitchEvent) and ev.switch_type == "model":
            prev = _valid_model_name(ev.previous_value)
            if prev:
                return prev
            break
    inherited = _origin_primary_model(origin)
    if inherited:
        return inherited
    for ev in session.events:
        if isinstance(ev, AssistantMessageEvent):
            msg_model = _valid_model_name(ev.model)
            if msg_model:
                return msg_model
    return "claude-sonnet-4-5"


class _ClaudeWriterState:
    def __init__(
        self,
        session: CanonicalSession,
        target_session_id: str,
        effective_cwd: str,
        origin: OriginStamp,
        *,
        include_reasoning: bool = False,
    ) -> None:
        self.session = session
        self.target_session_id = target_session_id
        self.effective_cwd = effective_cwd
        self.include_reasoning = include_reasoning
        self.origin_block = format_origin_block(origin, "claude")
        self.records: list[dict[str, object]] = []
        self.parent_uuid: str | None = None
        self.current_model = _derive_initial_model(session, origin)
        self.inline_buffer: list[str] = []
        self.origin_emitted = False
        self._open_assistant_msg_id: str | None = None
        self._call_id_map: dict[str, str] = {}

    def _next_assistant_msg_id(self) -> str:
        if self._open_assistant_msg_id is None:
            self._open_assistant_msg_id = f"msg_{uuid.uuid4().hex[:24]}"
        return self._open_assistant_msg_id

    def _safe_call_id(self, raw_id: str) -> str:
        if raw_id not in self._call_id_map:
            self._call_id_map[raw_id] = _sanitize_claude_tool_id(raw_id)
        return self._call_id_map[raw_id]

    def _base_record(
        self,
        rtype: str,
        timestamp: str | None,
        extra: dict[str, object],
        parent_override: tuple[bool, str | None] = (False, None),
    ) -> dict[str, object]:
        rec_uuid = str(uuid.uuid4())
        parent_val = parent_override[1] if parent_override[0] else self.parent_uuid
        rec: dict[str, object] = {
            "type": rtype,
            "uuid": rec_uuid,
            "parentUuid": parent_val,
            "sessionId": self.target_session_id,
            "cwd": self.effective_cwd,
            "version": "2.1.209",
            "userType": "external",
            "isSidechain": False,
            "timestamp": _now_ts(timestamp),
        }
        if self.session.git_branch:
            rec["gitBranch"] = self.session.git_branch
        rec.update(extra)
        self.parent_uuid = rec_uuid
        self.records.append(rec)
        return rec

    def _consume_prefix_blocks(self) -> str:
        blocks: list[str] = []
        if not self.origin_emitted:
            blocks.append(self.origin_block)
            self.origin_emitted = True
        if self.inline_buffer:
            blocks.extend(self.inline_buffer)
            self.inline_buffer.clear()
        return "\n\n".join(blocks)

    def emit_user_message(self, ev: UserMessageEvent) -> None:
        self._open_assistant_msg_id = None
        prefix = self._consume_prefix_blocks()
        combined_text = f"{prefix}\n\n{ev.text}" if prefix and ev.text else (prefix or ev.text)
        if ev.attachments:
            blocks: list[dict[str, object]] = []
            if combined_text:
                blocks.append({"type": "text", "text": combined_text})
            blocks.extend(_file_block(a) for a in ev.attachments)
            content: object = blocks
        else:
            content = combined_text
        self._base_record(
            "user",
            ev.timestamp,
            {"message": {"role": "user", "content": content}},
        )

    def emit_assistant_message(self, ev: AssistantMessageEvent) -> None:
        msg_id = self._next_assistant_msg_id()
        prefix = self._consume_prefix_blocks()
        combined_text = f"{prefix}\n\n{ev.text}" if prefix and ev.text else (prefix or ev.text)
        self._base_record(
            "assistant",
            ev.timestamp,
            {
                "message": {
                    "id": msg_id,
                    "role": "assistant",
                    "model": self.current_model,
                    "content": [{"type": "text", "text": combined_text}],
                }
            },
        )

    def emit_tool_exchange(self, ev: ToolExchangeEvent) -> None:
        emitted_name, meta_line = encode_tool_name(ev.source_harness, ev.tool_name, "claude")
        out_text = f"{meta_line}\n{ev.output_text}" if meta_line else ev.output_text
        call_id = self._safe_call_id(ev.call_id)
        msg_id = self._next_assistant_msg_id()
        self._base_record(
            "assistant",
            ev.timestamp,
            {
                "message": {
                    "id": msg_id,
                    "role": "assistant",
                    "model": self.current_model,
                    "content": [
                        {
                            "type": "tool_use",
                            "id": call_id,
                            "name": emitted_name,
                            "input": _parse_json_dict(ev.arguments_json),
                        }
                    ],
                }
            },
        )
        self._open_assistant_msg_id = None
        if ev.output_attachments:
            res_blocks: list[dict[str, object]] = []
            if out_text:
                res_blocks.append({"type": "text", "text": out_text})
            res_blocks.extend(_file_block(a) for a in ev.output_attachments)
            result_content: object = res_blocks
        else:
            # Claude refuses to continue a session that holds a failed call without a word of output.
            result_content = out_text or ("(no output)" if ev.is_error else "")
        self._base_record(
            "user",
            ev.completed_at or ev.timestamp,
            {
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": call_id,
                            "content": result_content,
                            "is_error": ev.is_error,
                        }
                    ],
                }
            },
        )

    def emit_compaction(self, ev: CompactionEvent) -> None:
        self._open_assistant_msg_id = None
        prev_parent = self.parent_uuid
        self._base_record(
            "system",
            ev.timestamp,
            {
                "subtype": "compact_boundary",
                "content": "Conversation compacted",
                "logicalParentUuid": prev_parent,
                "compactMetadata": {"trigger": "auto" if ev.auto else "manual"},
            },
            parent_override=(True, None),
        )
        body_parts: list[str] = []
        if ev.summary_text:
            body_parts.append(ev.summary_text)
        if ev.recent_context:
            body_parts.append(ev.recent_context)
        body = "\n\n".join(body_parts)
        if ev.archive_path and ev.archive_path not in body:
            body = f"{body}\n\nArchive: {ev.archive_path}" if body else f"Archive: {ev.archive_path}"
        self._base_record(
            "user",
            ev.timestamp,
            {
                "isCompactSummary": True,
                "message": {"role": "user", "content": body},
            },
        )

    def _append_to_record(self, rec: dict[str, object], payload: str) -> bool:
        if rec.get("type") not in {"assistant", "user"} or rec.get("isCompactSummary"):
            return False
        msg = rec.get("message")
        if not isinstance(msg, dict):
            return False
        content = msg.get("content")
        if isinstance(content, str):
            msg["content"] = f"{content}\n\n{payload}" if content else payload
            return True
        if not isinstance(content, list):
            return False
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content):
            return False
        for block in reversed(content):
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                block["text"] = f"{block['text']}\n\n{payload}" if block["text"] else payload
                return True
        content.insert(0, {"type": "text", "text": payload})
        return True

    def flush_remaining_inline(self) -> None:
        if not self.inline_buffer and self.origin_emitted:
            return
        payload = self._consume_prefix_blocks()
        if not payload:
            return
        for rec in reversed(self.records):
            if self._append_to_record(rec, payload):
                return

    def _emit_non_turn_event(
        self,
        ev: TimelineEvent,
        memories: list[MemorySnapshotEvent],
        latest_todos: list[ArtifactSnapshotEvent],
    ) -> None:
        if isinstance(ev, MemorySnapshotEvent):
            memories.append(ev)
            self.inline_buffer.append(format_rehitch_event(ev))
        elif isinstance(ev, ReasoningSummaryEvent):
            if self.include_reasoning and ev.summary_text:
                self.inline_buffer.append(format_rehitch_event(ev))
        elif isinstance(ev, StateSwitchEvent):
            if ev.switch_type == "model" and ev.new_value and not ev.new_value.startswith("<"):
                self.current_model = ev.new_value
            self.inline_buffer.append(format_rehitch_event(ev))
        else:
            if isinstance(ev, ArtifactSnapshotEvent) and ev.artifact_kind == "todo_list" and ev.todo_items:
                latest_todos.append(ev)
            self.inline_buffer.append(format_rehitch_event(ev))

    def emit_event(
        self,
        ev: TimelineEvent,
        memories: list[MemorySnapshotEvent],
        latest_todos: list[ArtifactSnapshotEvent],
    ) -> None:
        if isinstance(ev, UserMessageEvent):
            self.emit_user_message(ev)
        elif isinstance(ev, AssistantMessageEvent):
            self.emit_assistant_message(ev)
        elif isinstance(ev, ToolExchangeEvent):
            self.emit_tool_exchange(ev)
        elif isinstance(ev, CompactionEvent):
            self.emit_compaction(ev)
        else:
            self._emit_non_turn_event(ev, memories, latest_todos)


def _select_primary_todo(todos: list[ArtifactSnapshotEvent]) -> ArtifactSnapshotEvent:
    non_subagent = [t for t in todos if "-agent-" not in t.source_relpath or "sub" not in t.source_relpath]
    return non_subagent[-1] if non_subagent else todos[-1]


def write_claude_session(
    session: CanonicalSession,
    origin: OriginStamp,
    options: TransferOptions,
    claude_home: Path,
    journal: ITransactionJournal,
) -> WrittenTarget:

    """

    Serialize a `CanonicalSession` into a native Claude Code project JSONL file and sidecars.


    Parameters
    ----------
    session : CanonicalSession
        Window-fitted canonical timeline ready for Claude emission.
    origin : OriginStamp
        Current transfer origin metadata stamped on the initial message.
    options : TransferOptions
        Conversion options governing CWD override and memory sync.
    claude_home : Path
        Target Claude configuration root (`~/.claude`).
    journal : ITransactionJournal
        Atomic filesystem journal staging exclusive JSONL creation and sidecar backups.


    Returns
    -------
    WrittenTarget
        Primary JSONL path, sidecars, fresh UUIDv4 session ID, and native resume command.


    Raises
    ------
    None.

    """

    target_session_id = str(uuid.uuid4())
    effective_cwd = options.cwd_override or session.cwd or str(Path.cwd())
    slug = claude_project_slug(effective_cwd)
    target_path = claude_home / "projects" / slug / f"{target_session_id}.jsonl"

    writer = _ClaudeWriterState(
        session,
        target_session_id,
        effective_cwd,
        origin,
        include_reasoning=(options.include_reasoning is True),
    )
    memories: list[MemorySnapshotEvent] = []
    latest_todos_list: list[ArtifactSnapshotEvent] = []

    for ev in session.events:
        writer.emit_event(ev, memories, latest_todos_list)

    writer.flush_remaining_inline()
    if session.title:
        writer.records.append(
            {
                "type": "custom-title",
                "customTitle": session.title,
                "sessionId": target_session_id,
            }
        )

    write_jsonl_atomic(target_path, writer.records, journal)
    sidecars: list[str] = []
    if latest_todos_list:
        chosen_todo = _select_primary_todo(latest_todos_list)
        todo_path = write_claude_todo_sidecar(
            claude_home, target_session_id, chosen_todo.todo_items, journal
        )
        if todo_path is not None:
            sidecars.append(todo_path)
    if options.sync_memories and memories:
        mem_path = sync_claude_memory_file(
            claude_home,
            effective_cwd,
            origin.source_harness,
            memories,
            journal,
        )
        if mem_path is not None:
            sidecars.append(mem_path)

    return WrittenTarget(
        target_harness="claude",
        target_session_id=target_session_id,
        primary_path=str(target_path),
        sidecar_paths=tuple(sidecars),
        resume_command=f"claude --resume {target_session_id}",
    )
