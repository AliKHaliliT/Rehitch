import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import claude_project_slug, write_jsonl_atomic
from rehitch.adapters.harnesses.claude.memory_io import sync_claude_memory_file
from rehitch.adapters.harnesses.claude.todo_plan_io import write_claude_todo_sidecar
from rehitch.domain.interfaces import ITransactionJournal
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    MediaAttachment,
    ReasoningSummaryEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget
from rehitch.services.formatting import encode_tool_name, format_origin_block, format_rehitch_event


def _now_ts(fallback: str | None = None) -> str:
    return fallback or datetime.now(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _image_block(att: MediaAttachment) -> dict[str, object]:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": att.mime_type,
            "data": att.base64_data,
        },
    }


def _parse_json_dict(arguments_json: str) -> dict[str, object]:
    try:
        loaded = json.loads(arguments_json)
        return loaded if isinstance(loaded, dict) else {"raw_input": arguments_json}
    except json.JSONDecodeError:
        return {"raw_input": arguments_json}


class _ClaudeWriterState:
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
        self.origin_block = format_origin_block(origin, "claude")
        self.records: list[dict[str, object]] = []
        self.parent_uuid: str | None = None
        self.current_model = session.primary_model or "claude-sonnet-4-5"
        self.inline_buffer: list[str] = []
        self.origin_emitted = False

    def _base_record(
        self,
        rtype: str,
        timestamp: str | None,
        extra: dict[str, object],
    ) -> dict[str, object]:
        rec_uuid = str(uuid.uuid4())
        rec: dict[str, object] = {
            "type": rtype,
            "uuid": rec_uuid,
            "parentUuid": self.parent_uuid,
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
        prefix = self._consume_prefix_blocks()
        combined_text = f"{prefix}\n\n{ev.text}" if prefix and ev.text else (prefix or ev.text)
        if ev.attachments:
            content: object = [{"type": "text", "text": combined_text}, *(_image_block(a) for a in ev.attachments)]
        else:
            content = combined_text
        self._base_record(
            "user",
            ev.timestamp,
            {"message": {"role": "user", "content": content}},
        )

    def emit_assistant_message(self, ev: AssistantMessageEvent) -> None:
        if ev.model:
            self.current_model = ev.model
        prefix = self._consume_prefix_blocks()
        combined_text = f"{prefix}\n\n{ev.text}" if prefix and ev.text else (prefix or ev.text)
        self._base_record(
            "assistant",
            ev.timestamp,
            {
                "message": {
                    "role": "assistant",
                    "model": self.current_model,
                    "content": [{"type": "text", "text": combined_text}],
                }
            },
        )

    def emit_tool_exchange(self, ev: ToolExchangeEvent) -> None:
        emitted_name, meta_line = encode_tool_name(ev.source_harness, ev.tool_name, "claude")
        out_text = f"{meta_line}\n{ev.output_text}" if meta_line else ev.output_text
        self._base_record(
            "assistant",
            ev.timestamp,
            {
                "message": {
                    "role": "assistant",
                    "model": self.current_model,
                    "content": [
                        {
                            "type": "tool_use",
                            "id": ev.call_id,
                            "name": emitted_name,
                            "input": _parse_json_dict(ev.arguments_json),
                        }
                    ],
                }
            },
        )
        result_content: object = (
            [{"type": "text", "text": out_text}, *(_image_block(a) for a in ev.output_attachments)]
            if ev.output_attachments
            else out_text
        )
        self._base_record(
            "user",
            ev.completed_at or ev.timestamp,
            {
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": ev.call_id,
                            "content": result_content,
                            "is_error": ev.is_error,
                        }
                    ],
                }
            },
        )

    def emit_compaction(self, ev: CompactionEvent) -> None:
        self._base_record(
            "system",
            ev.timestamp,
            {
                "subtype": "compact_boundary",
                "content": "Conversation compacted",
                "logicalParentUuid": self.parent_uuid,
            },
        )
        body = ev.summary_text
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

    def flush_remaining_inline(self) -> None:
        if not self.inline_buffer:
            return
        payload = self._consume_prefix_blocks()
        for rec in reversed(self.records):
            if rec.get("type") not in {"assistant", "user"} or rec.get("isCompactSummary"):
                continue
            msg = rec.get("message")
            if not isinstance(msg, dict):
                continue
            content = msg.get("content")
            if isinstance(content, str):
                msg["content"] = f"{content}\n\n{payload}"
                return
            if isinstance(content, list) and any(
                isinstance(b, dict) and b.get("type") == "text" for b in content
            ):
                for block in reversed(content):
                    if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                        block["text"] = f"{block['text']}\n\n{payload}"
                        return


    def emit_event(
        self,
        ev: TimelineEvent,
        memories: list[MemorySnapshotEvent],
        latest_todos: list[ArtifactSnapshotEvent],
    ) -> None:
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
        else:
            if isinstance(ev, ArtifactSnapshotEvent) and ev.artifact_kind == "todo_list" and ev.todo_items:
                latest_todos.append(ev)
            self.inline_buffer.append(format_rehitch_event(ev))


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
    written : WrittenTarget
        Primary JSONL path, sidecars, fresh UUIDv4 session ID, and native resume command.


    Raises
    ------
    None.

    """

    target_session_id = str(uuid.uuid4())
    effective_cwd = options.cwd_override or session.cwd or str(Path.cwd())
    slug = claude_project_slug(effective_cwd)
    target_path = claude_home / "projects" / slug / f"{target_session_id}.jsonl"

    writer = _ClaudeWriterState(session, target_session_id, effective_cwd, origin)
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
        todo_path = write_claude_todo_sidecar(
            claude_home, target_session_id, latest_todos_list[-1].todo_items, journal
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
