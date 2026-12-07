import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from rehitch.adapters.filesystem import read_bounded_jsonl
from rehitch.adapters.harnesses.claude.graph_walker import extract_active_records
from rehitch.adapters.harnesses.claude.memory_io import read_claude_memories
from rehitch.adapters.harnesses.claude.subagent_reader import read_claude_subagents
from rehitch.adapters.harnesses.claude.todo_plan_io import read_claude_todos_and_plans
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    MediaAttachment,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import OriginStamp, ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.formatting import decode_tool_name, extract_embedded_rehitch_items


def _string_val(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _extract_claude_meta(records: Sequence[Mapping[str, object]], path: Path) -> dict[str, str | None]:
    meta: dict[str, str | None] = {
        "session_id": path.stem,
        "cwd": None,
        "git_branch": None,
        "title": None,
        "cli_version": None,
        "started_at": None,
        "updated_at": None,
    }
    for rec in records:
        if val := _string_val(rec.get("sessionId")):
            meta["session_id"] = val
        if val := _string_val(rec.get("cwd")):
            meta["cwd"] = val
        if val := _string_val(rec.get("gitBranch")):
            meta["git_branch"] = val
        if val := _string_val(rec.get("version")):
            meta["cli_version"] = val
        if rec.get("type") in {"custom-title", "ai-title"}:
            title_val = _string_val(rec.get("customTitle")) or _string_val(rec.get("aiTitle"))
            if title_val:
                meta["title"] = title_val
        if ts := _string_val(rec.get("timestamp")):
            meta["started_at"] = meta["started_at"] or ts
            meta["updated_at"] = ts
    return meta


def _parse_image_block(block: Mapping[str, object]) -> MediaAttachment | None:
    src = block.get("source")
    if isinstance(src, Mapping) and src.get("type") == "base64":
        data = _string_val(src.get("data"))
        mime = _string_val(src.get("media_type")) or "image/png"
        if data:
            return MediaAttachment(mime_type=mime, base64_data=data)
    return None


def _tool_result_text_and_images(content: object) -> tuple[str, tuple[MediaAttachment, ...]]:
    if isinstance(content, str):
        return content, ()
    if isinstance(content, list):
        texts: list[str] = []
        images: list[MediaAttachment] = []
        for item in content:
            if isinstance(item, Mapping):
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    texts.append(item["text"])
                elif item.get("type") == "image":
                    img = _parse_image_block(item)
                    if img is not None:
                        images.append(img)
        return "\n".join(texts), tuple(images)
    return str(content), ()


def _canonical_args_json(raw_input: object) -> str:
    if isinstance(raw_input, dict):
        return json.dumps(raw_input, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return json.dumps({"raw_input": str(raw_input)}, ensure_ascii=False, separators=(",", ":"))


class _ClaudeParseState:
    def __init__(self, session_id: str, subagents: dict[str, SubagentRunEvent]) -> None:
        self.session_id = session_id
        self.subagents = subagents
        self.events: list[TimelineEvent] = []
        self.origins: list[OriginStamp] = []
        self.turn_index = -1
        self.prev_model: str | None = None
        self.primary_model: str | None = None
        self.pending_tools: dict[str, tuple[int, str, str, str | None]] = {}
        self.consumed_subagents: set[str] = set()
        self.inferred_switch_ids: set[int] = set()

    def _ref(self, rec_idx: int, block_idx: int | None, rec_type: str, native_id: str | None = None) -> ProvenanceRef:
        return ProvenanceRef(
            source_harness="claude",
            source_session_id=self.session_id,
            record_index=rec_idx,
            block_index=block_idx,
            native_record_type=rec_type,
            native_id=native_id,
        )

    def _append_embedded(self, text: str) -> str:
        origins, embedded, cleaned = extract_embedded_rehitch_items(text)
        if origins and not self.origins:
            self.origins.extend(origins)
        self.events.extend(embedded)
        return cleaned

    def handle_compact_record(self, rec: Mapping[str, object], rec_idx: int) -> None:
        summary = ""
        msg = rec.get("message")
        if isinstance(msg, Mapping):
            content = msg.get("content")
            if isinstance(content, str):
                summary = content
        if summary or rec.get("subtype") == "compact_boundary":
            if summary:
                self.events.append(
                    CompactionEvent(
                        summary_text=summary,
                        auto=True,
                        timestamp=_string_val(rec.get("timestamp")),
                        turn_index=max(0, self.turn_index),
                        provenance=self._ref(rec_idx, None, "compact_summary"),
                    )
                )

    def _handle_user_string(
        self,
        content: str,
        rec: Mapping[str, object],
        rec_idx: int,
        ts: str | None,
    ) -> None:
        origins, embedded, cleaned = extract_embedded_rehitch_items(content)
        if origins and not self.origins:
            self.origins.extend(origins)
        self.events.extend(embedded)
        if cleaned or (not origins and not embedded and content.strip()):
            self.turn_index += 1
            self.events.append(
                UserMessageEvent(
                    text=cleaned,
                    timestamp=ts,
                    turn_index=self.turn_index,
                    provenance=self._ref(rec_idx, 0, "user", _string_val(rec.get("uuid"))),
                )
            )

    def _collect_user_blocks(
        self,
        content: list[object],
    ) -> tuple[list[str], list[MediaAttachment], list[tuple[int, Mapping[str, object]]]]:
        text_parts: list[str] = []
        attachments: list[MediaAttachment] = []
        tool_results: list[tuple[int, Mapping[str, object]]] = []
        for b_idx, block in enumerate(content):
            if not isinstance(block, Mapping):
                continue
            b_type = block.get("type")
            if b_type == "tool_result":
                tool_results.append((b_idx, block))
            elif b_type == "text" and isinstance(block.get("text"), str):
                text_parts.append(block["text"])
            elif b_type == "image":
                img = _parse_image_block(block)
                if img is not None:
                    attachments.append(img)
        return text_parts, attachments, tool_results

    def handle_user(self, rec: Mapping[str, object], rec_idx: int) -> None:
        msg = rec.get("message")
        if not isinstance(msg, Mapping):
            return
        content = msg.get("content")
        ts = _string_val(rec.get("timestamp"))
        if isinstance(content, str):
            self._handle_user_string(content, rec, rec_idx, ts)
            return
        if not isinstance(content, list):
            return
        text_parts, attachments, tool_results = self._collect_user_blocks(content)
        if text_parts or attachments:
            raw_joined = "\n".join(text_parts)
            origins, embedded, cleaned = extract_embedded_rehitch_items(raw_joined)
            if origins and not self.origins:
                self.origins.extend(origins)
            self.events.extend(embedded)
            if cleaned or attachments or (not origins and not embedded):
                self.turn_index += 1
                self.events.append(
                    UserMessageEvent(
                        text=cleaned,
                        attachments=tuple(attachments),
                        timestamp=ts,
                        turn_index=self.turn_index,
                        provenance=self._ref(rec_idx, 0, "user", _string_val(rec.get("uuid"))),
                    )
                )
        for b_idx, block in tool_results:
            self._pair_tool_result(block, rec_idx, b_idx, ts)

    def _pair_tool_result(
        self,
        block: Mapping[str, object],
        rec_idx: int,
        block_idx: int,
        ts: str | None,
    ) -> None:
        call_id = str(block.get("tool_use_id") or f"call_{rec_idx}_{block_idx}")
        t_idx, raw_name, args_json, call_ts = self.pending_tools.pop(
            call_id, (max(0, self.turn_index), "unknown_tool", "{}", ts)
        )
        raw_out, out_imgs = _tool_result_text_and_images(block.get("content", ""))
        src_harness, decoded_name, clean_out = decode_tool_name(raw_name, "claude", raw_out)
        self.events.append(
            ToolExchangeEvent(
                call_id=call_id,
                tool_name=decoded_name,
                source_harness=src_harness,
                arguments_json=args_json,
                output_text=clean_out,
                output_attachments=out_imgs,
                is_error=bool(block.get("is_error", False)),
                timestamp=call_ts,
                completed_at=ts,
                turn_index=t_idx,
                provenance=self._ref(rec_idx, block_idx, "tool_result", call_id),
            )
        )
        self._maybe_attach_subagent(decoded_name, clean_out, t_idx)

    def _maybe_attach_subagent(self, tool_name: str, out_text: str, turn_idx: int) -> None:
        if tool_name not in {"Agent", "Task"}:
            return
        for agent_id, run in self.subagents.items():
            if agent_id in self.consumed_subagents:
                continue
            if agent_id in out_text or len(self.subagents) == 1:
                self.consumed_subagents.add(agent_id)
                self.events.append(run.model_copy(update={"turn_index": turn_idx}))
                return

    def handle_assistant(self, rec: Mapping[str, object], rec_idx: int) -> None:
        msg = rec.get("message")
        if not isinstance(msg, Mapping):
            return
        ts = _string_val(rec.get("timestamp"))
        model = _string_val(msg.get("model"))
        if model and not model.startswith("<"):
            if self.primary_model is None:
                self.primary_model = model
            if self.prev_model is not None and model != self.prev_model:
                sw = StateSwitchEvent(
                    switch_type="model",
                    previous_value=self.prev_model,
                    new_value=model,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=self._ref(rec_idx, None, "model_switch"),
                )
                self.inferred_switch_ids.add(id(sw))
                self.events.append(sw)
            self.prev_model = model

        content = msg.get("content")
        if isinstance(content, str):
            cleaned = self._append_embedded(content)
            if cleaned:
                self.events.append(
                    AssistantMessageEvent(
                        text=cleaned,
                        model=model,
                        timestamp=ts,
                        turn_index=max(0, self.turn_index),
                        provenance=self._ref(rec_idx, 0, "assistant", _string_val(rec.get("uuid"))),
                    )
                )
            return
        if not isinstance(content, list):
            return

        for b_idx, block in enumerate(content):
            if not isinstance(block, Mapping):
                continue
            self._handle_assistant_block(block, rec_idx, b_idx, model, ts, _string_val(rec.get("uuid")))

    def _handle_assistant_block(
        self,
        block: Mapping[str, object],
        rec_idx: int,
        b_idx: int,
        model: str | None,
        ts: str | None,
        msg_uuid: str | None,
    ) -> None:
        b_type = block.get("type")
        turn_idx = max(0, self.turn_index)
        if b_type == "thinking":
            summary = str(block.get("thinking") or "")
            sig_present = bool(block.get("signature"))
            self.events.append(
                ReasoningSummaryEvent(
                    summary_text=summary,
                    opaque_signature_omitted=sig_present,
                    model=model,
                    timestamp=ts,
                    turn_index=turn_idx,
                    provenance=self._ref(rec_idx, b_idx, "thinking"),
                )
            )
        elif b_type == "redacted_thinking":
            self.events.append(
                ReasoningSummaryEvent(
                    summary_text="",
                    opaque_signature_omitted=True,
                    model=model,
                    timestamp=ts,
                    turn_index=turn_idx,
                    provenance=self._ref(rec_idx, b_idx, "redacted_thinking"),
                )
            )
        elif b_type == "text":
            raw_text = block.get("text")
            if isinstance(raw_text, str):
                cleaned = self._append_embedded(raw_text)
                if cleaned:
                    self.events.append(
                        AssistantMessageEvent(
                            text=cleaned,
                            model=model,
                            timestamp=ts,
                            turn_index=turn_idx,
                            provenance=self._ref(rec_idx, b_idx, "assistant", msg_uuid),
                        )
                    )
        elif b_type == "tool_use":
            cid = str(block.get("id") or f"call_{rec_idx}_{b_idx}")
            name = str(block.get("name") or "tool")
            args_json = _canonical_args_json(block.get("input", {}))
            self.pending_tools[cid] = (turn_idx, name, args_json, ts)

    def flush_incomplete_tools(self) -> None:
        for cid, (turn_idx, raw_name, args_json, ts) in self.pending_tools.items():
            src_harness, decoded_name, _ = decode_tool_name(raw_name, "claude")
            self.events.append(
                ToolExchangeEvent(
                    call_id=cid,
                    tool_name=decoded_name,
                    source_harness=src_harness,
                    arguments_json=args_json,
                    output_text="",
                    is_error=True,
                    timestamp=ts,
                    turn_index=turn_idx,
                    provenance=ProvenanceRef(
                        source_harness="claude",
                        source_session_id=self.session_id,
                        record_index=0,
                        native_record_type="incomplete_tool_call",
                        native_id=cid,
                    ),
                )
            )
        self.pending_tools.clear()


def read_claude_session(
    session_path: Path,
    claude_home: Path,
    max_source_bytes: int = 268_435_456,
    max_record_bytes: int = 67_108_864,
    max_records: int = 100_000,
) -> CanonicalSession:

    """

    Parse a Claude Code JSONL transcript and its companion directories into a `CanonicalSession`.


    Parameters
    ----------
    session_path : Path
        Filesystem path to `<claude_home>/projects/<slug>/<session_id>.jsonl`.
    claude_home : Path
        Root Claude configuration directory (`~/.claude`).
    max_source_bytes : int
        Maximum source JSONL size permitted before parsing.
    max_record_bytes : int
        Maximum UTF-8 byte length permitted for any JSONL line.
    max_records : int
        Maximum records read from one transcript file.


    Returns
    -------
    session : CanonicalSession
        Chronological domain session containing messages, tools, switches, subagents, todos, and memories.


    Raises
    ------
    CorruptSessionError
        When the JSONL file or parent graph violates structural bounds or contains cycles.

    """

    records, sha256 = read_bounded_jsonl(
        session_path,
        max_source_bytes=max_source_bytes,
        max_record_bytes=max_record_bytes,
        max_records=max_records,
    )
    if not records:
        raise CorruptSessionError(f"Empty Claude session transcript: {session_path}")

    meta = _extract_claude_meta(records, session_path)
    session_id = meta["session_id"] or session_path.stem
    active = extract_active_records(records)
    subagents = read_claude_subagents(
        session_path,
        session_id=session_id,
        max_source_bytes=max_source_bytes,
        max_record_bytes=max_record_bytes,
        max_records=max_records,
    )
    state = _ClaudeParseState(session_id=session_id, subagents=subagents)

    for idx, rec in enumerate(active):
        rtype = rec.get("type")
        if rec.get("isCompactSummary") or (rtype == "system" and rec.get("subtype") == "compact_boundary"):
            state.handle_compact_record(rec, idx)
        elif rtype == "user":
            state.handle_user(rec, idx)
        elif rtype == "assistant":
            state.handle_assistant(rec, idx)

    state.flush_incomplete_tools()
    for agent_id, run in subagents.items():
        if agent_id not in state.consumed_subagents:
            state.events.append(run.model_copy(update={"turn_index": max(0, state.turn_index)}))

    explicit_switches = {
        (ev.switch_type, ev.new_value)
        for ev in state.events
        if isinstance(ev, StateSwitchEvent) and id(ev) not in state.inferred_switch_ids
    }
    filtered_events = [
        ev
        for ev in state.events
        if not (
            isinstance(ev, StateSwitchEvent)
            and id(ev) in state.inferred_switch_ids
            and (ev.switch_type, ev.new_value) in explicit_switches
        )
    ]

    existing_mem_keys = {
        (ev.scope, ev.title) for ev in filtered_events if isinstance(ev, MemorySnapshotEvent)
    }
    sidecar_memories = (
        []
        if state.origins
        else [
            mem
            for mem in read_claude_memories(claude_home, meta["cwd"], session_id)
            if (mem.scope, mem.title) not in existing_mem_keys
        ]
    )

    existing_art_kinds = {
        ev.artifact_kind for ev in filtered_events if isinstance(ev, ArtifactSnapshotEvent)
    }
    existing_art_keys = {
        (ev.artifact_kind, ev.source_relpath)
        for ev in filtered_events
        if isinstance(ev, ArtifactSnapshotEvent)
    }
    sidecar_artifacts = [
        art
        for art in read_claude_todos_and_plans(
            claude_home, session_id, cast(Sequence[Mapping[str, object]], records)
        )
        if (art.artifact_kind, art.source_relpath) not in existing_art_keys
        and (not state.origins or art.artifact_kind not in existing_art_kinds)
    ]

    all_events: tuple[TimelineEvent, ...] = (*sidecar_memories, *sidecar_artifacts, *filtered_events)
    return CanonicalSession(
        session_id=session_id,
        source_harness="claude",
        source_path=str(session_path),
        source_sha256=sha256,
        cwd=meta["cwd"],
        title=meta["title"],
        started_at=meta["started_at"],
        updated_at=meta["updated_at"],
        cli_version=meta["cli_version"],
        primary_model=state.primary_model,
        primary_provider="anthropic",
        git_branch=meta["git_branch"],
        origin_chain=tuple(state.origins),
        events=all_events,
        raw_record_count=len(records),
    )
