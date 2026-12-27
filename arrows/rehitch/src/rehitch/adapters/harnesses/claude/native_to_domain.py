import base64
import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath
from typing import cast

from rehitch.adapters.filesystem import read_bounded_jsonl
from rehitch.adapters.harnesses.claude.graph_walker import extract_active_records
from rehitch.adapters.harnesses.claude.memory_io import read_claude_memories
from rehitch.adapters.harnesses.claude.subagent_reader import read_claude_subagents
from rehitch.adapters.harnesses.claude.todo_plan_io import read_claude_todos_and_plans
from rehitch.core.json_text import load_json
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
from rehitch.services.normalization import file_note

# No block is given back once it is matched, so the first tag that nothing closes ends the search.
_FILE_BLOCKS = frozenset({"image", "document"})
_LOCAL_COMMAND_BLOCKS_RE = re.compile(
    r"(?:<(?P<tag>command-name|command-message|command-args|local-command-stdout|local-command-caveat)>"
    r".*?</(?P=tag)>\s*)++",
    re.DOTALL,
)


def is_claude_local_command_wrapper(text: str) -> bool:

    """

    Check whether a Claude user text payload contains only local CLI slash-command wrapper tags.


    Parameters
    ----------
    text : str
        Raw user message text from a Claude Code JSONL record.


    Returns
    -------
    is_wrapper : bool
        `True` when `text` holds at least one local command wrapper block and no user prose outside it.


    Raises
    ------
    None.

    """

    return _LOCAL_COMMAND_BLOCKS_RE.fullmatch(text.strip()) is not None


def _string_val(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _parse_iso_epoch(ts: str | None) -> float | None:
    if not ts or not ts.strip():
        return None
    try:
        dt = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).timestamp()


def _has_post_transfer_activity(
    events: Sequence[TimelineEvent],
    origins: Sequence[OriginStamp],
    updated_at: str | None,
) -> bool:
    if not origins:
        return True
    origin_ts = _parse_iso_epoch(origins[-1].transferred_at)
    if origin_ts is None:
        return False
    for ev in events:
        ev_ts = _parse_iso_epoch(ev.timestamp)
        if ev_ts is not None and ev_ts > origin_ts + 1.0:
            return True
    upd_ts = _parse_iso_epoch(updated_at)
    return upd_ts is not None and upd_ts > origin_ts + 1.0


def _leading_tag_end(raw_text: str) -> int:
    pos = 0
    n = len(raw_text)
    while pos < n:
        while pos < n and raw_text[pos].isspace():
            pos += 1
        if raw_text.startswith("<rehitch-origin", pos):
            end = raw_text.find("</rehitch-origin>", pos)
            if end < 0:
                break
            pos = end + len("</rehitch-origin>")
        elif raw_text.startswith("<rehitch-event", pos):
            end = raw_text.find("</rehitch-event>", pos)
            if end < 0:
                break
            pos = end + len("</rehitch-event>")
        else:
            break
    return pos


def _split_embedded_around_prose(
    raw_text: str,
) -> tuple[tuple[OriginStamp, ...], list[TimelineEvent], list[TimelineEvent], str]:
    origins, embedded, cleaned = extract_embedded_rehitch_items(raw_text)
    if not embedded or not cleaned:
        return origins, embedded, [], cleaned
    if not raw_text.lstrip().startswith(("<rehitch-origin", "<rehitch-event")):
        return origins, [], embedded, cleaned
    if not raw_text.rstrip().endswith("</rehitch-event>"):
        return origins, embedded, [], cleaned
    pos = _leading_tag_end(raw_text)
    _, leading, _ = extract_embedded_rehitch_items(raw_text[:pos])
    _, trailing, _ = extract_embedded_rehitch_items(raw_text[pos:])
    if len(leading) + len(trailing) == len(embedded):
        return origins, leading, trailing, cleaned
    return origins, embedded, [], cleaned


def _apply_meta_record(
    rec: Mapping[str, object],
    meta: dict[str, str | None],
    has_custom_title: bool,
) -> bool:
    for src_key, dst_key in (
        ("sessionId", "session_id"),
        ("cwd", "cwd"),
        ("gitBranch", "git_branch"),
        ("version", "cli_version"),
    ):
        if val := _string_val(rec.get(src_key)):
            meta[dst_key] = val
    rtype = rec.get("type")
    if rtype == "custom-title" and (title_val := _string_val(rec.get("customTitle"))):
        meta["title"] = title_val
        has_custom_title = True
    elif rtype == "ai-title" and not has_custom_title and (title_val := _string_val(rec.get("aiTitle"))):
        meta["title"] = title_val
    if ts := _string_val(rec.get("timestamp")):
        meta["started_at"] = meta["started_at"] or ts
        meta["updated_at"] = ts
    return has_custom_title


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
    has_custom_title = False
    for rec in records:
        has_custom_title = _apply_meta_record(rec, meta, has_custom_title)
    return meta


def _text_attachment(text: str, name: str | None, mime: str = "text/plain") -> MediaAttachment:
    encoded = base64.b64encode(text.encode("utf-8", "replace")).decode("ascii")
    return MediaAttachment(mime_type=mime, base64_data=encoded, filename=name)


def _parse_file_block(block: Mapping[str, object]) -> MediaAttachment | str:
    src = block.get("source")
    source: Mapping[str, object] = src if isinstance(src, Mapping) else {}
    name = _string_val(block.get("title"))
    fallback = "image/png" if block.get("type") == "image" else "application/pdf"
    mime = _string_val(source.get("media_type")) or fallback
    data = _string_val(source.get("data"))
    if data and source.get("type") == "base64":
        return MediaAttachment(mime_type=mime, base64_data=data, filename=name)
    if data and source.get("type") == "text":
        return _text_attachment(data, name, mime)
    return file_note(name or str(block.get("type")), "its content is not in the session")


def _parse_mentioned_file(attachment: Mapping[str, object]) -> MediaAttachment | None:
    # What `@name` in a prompt brought in. Newer releases keep a bare reference, and the assistant then reads the file.
    raw = attachment.get("content")
    content: Mapping[str, object] = raw if isinstance(raw, Mapping) else {}
    inner = content.get("file")
    file: Mapping[str, object] = inner if isinstance(inner, Mapping) else {}
    name = _string_val(attachment.get("displayPath")) or _string_val(attachment.get("filename"))
    text, data = file.get("content"), _string_val(file.get("base64"))
    if isinstance(text, str):
        return _text_attachment(text, name)
    if data:
        fallback = "application/pdf" if content.get("type") == "pdf" else "image/png"
        return MediaAttachment(mime_type=_string_val(file.get("type")) or fallback, base64_data=data, filename=name)
    return None


def _tool_result_text_and_images(content: object) -> tuple[str, tuple[MediaAttachment, ...]]:
    if content is None:
        return "", ()
    if isinstance(content, str):
        return content, ()
    if isinstance(content, list):
        texts: list[str] = []
        images: list[MediaAttachment] = []
        for item in content:
            if isinstance(item, Mapping):
                if item.get("type") == "text" and isinstance(item.get("text"), str):
                    texts.append(item["text"])
                elif item.get("type") in _FILE_BLOCKS:
                    found = _parse_file_block(item)
                    if isinstance(found, str):
                        texts.append(found)
                    else:
                        images.append(found)
        return "\n".join(texts), tuple(images)
    return str(content), ()


def _name_read_files(files: tuple[MediaAttachment, ...], args_json: str) -> tuple[MediaAttachment, ...]:
    # What the assistant read comes back without a name, which only the call knows.
    if len(files) != 1 or files[0].filename:
        return files
    arguments = load_json(args_json)
    path = _string_val(arguments.get("file_path")) if isinstance(arguments, dict) else None
    return (files[0].model_copy(update={"filename": PureWindowsPath(path).name}),) if path else files


def _canonical_args_json(raw_input: object) -> str:
    if isinstance(raw_input, dict):
        return json.dumps(raw_input, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return json.dumps({"raw_input": str(raw_input)}, ensure_ascii=False, separators=(",", ":"))


def _extract_compact_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            item["text"]
            for item in content
            if isinstance(item, Mapping) and item.get("type") == "text" and isinstance(item.get("text"), str)
        ]
        return "\n".join(parts)
    return ""


def _extract_archive_path_from_summary(summary: str) -> str | None:
    for line in summary.splitlines():
        stripped = line.strip()
        if stripped.startswith("Archive: "):
            candidate = stripped.removeprefix("Archive: ").strip()
            if candidate:
                return candidate
    return None


class _ClaudeParseState:
    def __init__(self, session_id: str, subagents: dict[str, SubagentRunEvent]) -> None:
        self.session_id = session_id
        self.subagents = subagents
        self.events: list[TimelineEvent] = []
        self.origins: list[OriginStamp] = []
        self.turn_index = -1
        self.turn_timestamps: list[tuple[int, float]] = []
        self.prev_model: str | None = None
        self.primary_model: str | None = None
        self.pending_tools: dict[str, tuple[int, str, str, str | None, int]] = {}
        self.consumed_subagents: set[str] = set()
        self.inferred_switch_ids: set[int] = set()
        self.last_compact_auto: bool = True

    def _ref(self, rec_idx: int, block_idx: int | None, rec_type: str, native_id: str | None = None) -> ProvenanceRef:
        return ProvenanceRef(
            source_harness="claude",
            source_session_id=self.session_id,
            record_index=rec_idx,
            block_index=block_idx,
            native_record_type=rec_type,
            native_id=native_id,
        )

    def _record_turn_timestamp(self, turn_idx: int, ts: str | None) -> None:
        epoch = _parse_iso_epoch(ts)
        if epoch is not None:
            self.turn_timestamps.append((turn_idx, epoch))

    def handle_compact_record(self, rec: Mapping[str, object], rec_idx: int) -> None:
        if rec.get("type") == "system" and rec.get("subtype") == "compact_boundary":
            meta = rec.get("compactMetadata")
            if isinstance(meta, Mapping) and meta.get("trigger") == "manual":
                self.last_compact_auto = False
            else:
                self.last_compact_auto = True
            return
        msg = rec.get("message")
        summary = _extract_compact_text(msg.get("content")) if isinstance(msg, Mapping) else ""
        if summary:
            self.events.append(
                CompactionEvent(
                    summary_text=summary,
                    archive_path=_extract_archive_path_from_summary(summary),
                    auto=self.last_compact_auto,
                    timestamp=_string_val(rec.get("timestamp")),
                    turn_index=max(0, self.turn_index),
                    provenance=self._ref(rec_idx, None, "compact_summary"),
                )
            )
            self.last_compact_auto = True

    def _handle_user_string(
        self,
        content: str,
        rec: Mapping[str, object],
        rec_idx: int,
        ts: str | None,
    ) -> None:
        if is_claude_local_command_wrapper(content):
            return
        origins, leading, trailing, cleaned = _split_embedded_around_prose(content)
        if origins and not self.origins:
            self.origins.extend(origins)
        self.events.extend(leading)
        if cleaned or (not origins and not leading and not trailing and content.strip()):
            self.turn_index += 1
            self._record_turn_timestamp(self.turn_index, ts)
            self.events.append(
                UserMessageEvent(
                    text=cleaned,
                    timestamp=ts,
                    turn_index=self.turn_index,
                    provenance=self._ref(rec_idx, 0, "user", _string_val(rec.get("uuid"))),
                )
            )
        self.events.extend(trailing)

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
            elif b_type in _FILE_BLOCKS:
                found = _parse_file_block(block)
                if isinstance(found, str):
                    text_parts.append(found)
                else:
                    attachments.append(found)
        return text_parts, attachments, tool_results

    def _emit_user_blocks(
        self,
        text_parts: list[str],
        attachments: list[MediaAttachment],
        rec: Mapping[str, object],
        rec_idx: int,
        ts: str | None,
    ) -> None:
        raw_joined = "\n".join(text_parts)
        if not attachments and is_claude_local_command_wrapper(raw_joined):
            return
        origins, leading, trailing, cleaned = _split_embedded_around_prose(raw_joined)
        if origins and not self.origins:
            self.origins.extend(origins)
        self.events.extend(leading)
        if cleaned or attachments:
            self.turn_index += 1
            self._record_turn_timestamp(self.turn_index, ts)
            self.events.append(
                UserMessageEvent(
                    text=cleaned,
                    attachments=tuple(attachments),
                    timestamp=ts,
                    turn_index=self.turn_index,
                    provenance=self._ref(rec_idx, 0, "user", _string_val(rec.get("uuid"))),
                )
            )
        self.events.extend(trailing)

    def handle_attachment(self, rec: Mapping[str, object], rec_idx: int) -> None:
        raw = rec.get("attachment")
        if not isinstance(raw, Mapping):
            return
        if raw.get("type") == "queued_command":
            origin = raw.get("origin")
            author = origin.get("kind") if isinstance(origin, Mapping) else "human"
            if raw.get("commandMode", "prompt") == "prompt" and author == "human" and not raw.get("isMeta"):
                # Typed while the assistant was at work, and kept nowhere else.
                self.handle_user({**rec, "message": {"role": "user", "content": raw.get("prompt")}}, rec_idx)
            return
        found = _parse_mentioned_file(raw) if raw.get("type") == "file" else None
        if found is None:
            return
        for idx in range(len(self.events) - 1, -1, -1):
            event = self.events[idx]
            if isinstance(event, UserMessageEvent):
                self.events[idx] = event.model_copy(update={"attachments": (*event.attachments, found)})
                return

    def handle_user(self, rec: Mapping[str, object], rec_idx: int) -> None:
        if bool(rec.get("isMeta")):
            return
        msg = rec.get("message")
        if not isinstance(msg, Mapping):
            return
        content = msg.get("content")
        if content is None:
            return
        ts = _string_val(rec.get("timestamp"))
        if isinstance(content, str):
            self._handle_user_string(content, rec, rec_idx, ts)
            return
        if not isinstance(content, list):
            return
        text_parts, attachments, tool_results = self._collect_user_blocks(content)
        tur = rec.get("toolUseResult")
        tur_agent_id = _string_val(tur.get("agentId")) if isinstance(tur, Mapping) else None
        for b_idx, block in tool_results:
            self._pair_tool_result(block, rec_idx, b_idx, ts, tur_agent_id)
        if text_parts or attachments:
            self._emit_user_blocks(text_parts, attachments, rec, rec_idx, ts)

    def _pair_tool_result(
        self,
        block: Mapping[str, object],
        rec_idx: int,
        block_idx: int,
        ts: str | None,
        tur_agent_id: str | None = None,
    ) -> None:
        call_id = str(block.get("tool_use_id") or f"call_{rec_idx}_{block_idx}")
        t_idx, raw_name, args_json, call_ts, _ = self.pending_tools.pop(
            call_id, (max(0, self.turn_index), "unknown_tool", "{}", ts, len(self.events))
        )
        raw_out, out_imgs = _tool_result_text_and_images(block.get("content", ""))
        out_imgs = _name_read_files(out_imgs, args_json)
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
        self._maybe_attach_subagent(decoded_name, clean_out, t_idx, tur_agent_id)

    def _maybe_attach_subagent(
        self,
        tool_name: str,
        out_text: str,
        turn_idx: int,
        tur_agent_id: str | None = None,
    ) -> None:
        if tool_name not in {"Agent", "Task"}:
            return
        if tur_agent_id and tur_agent_id in self.subagents and tur_agent_id not in self.consumed_subagents:
            self.consumed_subagents.add(tur_agent_id)
            self.events.append(self.subagents[tur_agent_id].model_copy(update={"turn_index": turn_idx}))
            return
        for agent_id, run in self.subagents.items():
            if agent_id in self.consumed_subagents:
                continue
            if agent_id in out_text or len(self.subagents) == 1:
                self.consumed_subagents.add(agent_id)
                self.events.append(run.model_copy(update={"turn_index": turn_idx}))
                return

    def handle_assistant(self, rec: Mapping[str, object], rec_idx: int) -> None:
        if bool(rec.get("isApiErrorMessage")) or bool(rec.get("isMeta")):
            return
        msg = rec.get("message")
        if not isinstance(msg, Mapping):
            return
        ts = _string_val(rec.get("timestamp"))
        raw_model = _string_val(msg.get("model"))
        model = raw_model if (raw_model and not raw_model.startswith("<")) else None
        if model:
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
            self._emit_assistant_text(content, rec_idx, 0, model, ts, _string_val(rec.get("uuid")))
            return
        if not isinstance(content, list):
            return

        for b_idx, block in enumerate(content):
            if not isinstance(block, Mapping):
                continue
            self._handle_assistant_block(block, rec_idx, b_idx, model, ts, _string_val(rec.get("uuid")))

    def _emit_assistant_text(
        self,
        raw_text: str,
        rec_idx: int,
        b_idx: int,
        model: str | None,
        ts: str | None,
        msg_uuid: str | None,
    ) -> None:
        origins, leading, trailing, cleaned = _split_embedded_around_prose(raw_text)
        if origins and not self.origins:
            self.origins.extend(origins)
        self.events.extend(leading)
        if cleaned:
            self.events.append(
                AssistantMessageEvent(
                    text=cleaned,
                    model=model,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=self._ref(rec_idx, b_idx, "assistant", msg_uuid),
                )
            )
        self.events.extend(trailing)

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
                self._emit_assistant_text(raw_text, rec_idx, b_idx, model, ts, msg_uuid)
        elif b_type == "tool_use":
            cid = str(block.get("id") or f"call_{rec_idx}_{b_idx}")
            name = str(block.get("name") or "tool")
            args_json = _canonical_args_json(block.get("input", {}))
            self.pending_tools[cid] = (turn_idx, name, args_json, ts, len(self.events))

    def _turn_index_for_timestamp(self, ts: str | None) -> int:
        epoch = _parse_iso_epoch(ts)
        if epoch is None or not self.turn_timestamps:
            return max(0, self.turn_index)
        chosen = self.turn_timestamps[0][0]
        for turn_idx, turn_epoch in self.turn_timestamps:
            if turn_epoch <= epoch:
                chosen = turn_idx
        return chosen

    def attach_unmatched_subagents(self) -> None:
        for agent_id, run in self.subagents.items():
            if agent_id in self.consumed_subagents:
                continue
            target_turn = self._turn_index_for_timestamp(run.timestamp)
            self.events.append(run.model_copy(update={"turn_index": target_turn}))

    def flush_incomplete_tools(self) -> None:
        last_turn = max(0, self.turn_index)
        trailing_items: list[tuple[str, int, str, str, str | None]] = []
        orphan_insertions: list[tuple[int, ToolExchangeEvent]] = []
        for cid, (turn_idx, raw_name, args_json, ts, ev_pos) in self.pending_tools.items():
            src_harness, decoded_name, _ = decode_tool_name(raw_name, "claude")
            has_later_settled = any(
                isinstance(ev, (UserMessageEvent, AssistantMessageEvent)) and ev.turn_index > turn_idx
                for ev in self.events[ev_pos:]
            )
            if turn_idx < last_turn or has_later_settled:
                orphan_insertions.append(
                    (
                        ev_pos,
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
                                native_record_type="unmatched_tool_call",
                                native_id=cid,
                            ),
                        ),
                    )
                )
            else:
                trailing_items.append((cid, turn_idx, raw_name, args_json, ts))

        for offset, (pos, ev) in enumerate(sorted(orphan_insertions, key=lambda item: item[0])):
            self.events.insert(pos + offset, ev)

        for cid, turn_idx, raw_name, args_json, ts in trailing_items:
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


def _dedup_inferred_switches(
    events: list[TimelineEvent],
    inferred_ids: set[int],
) -> list[TimelineEvent]:
    explicit_turns: dict[tuple[str, str], list[int]] = {}
    for ev in events:
        if isinstance(ev, StateSwitchEvent) and id(ev) not in inferred_ids:
            explicit_turns.setdefault((ev.switch_type, ev.new_value), []).append(ev.turn_index)
    result: list[TimelineEvent] = []
    for ev in events:
        if isinstance(ev, StateSwitchEvent) and id(ev) in inferred_ids:
            bucket = explicit_turns.get((ev.switch_type, ev.new_value), [])
            matched_idx = next((i for i, t in enumerate(bucket) if abs(t - ev.turn_index) <= 1), None)
            if matched_idx is not None:
                bucket.pop(matched_idx)
                continue
        result.append(ev)
    return result


def _merge_claude_sidecars(
    session_path: Path,
    claude_home: Path,
    cwd: str | None,
    session_id: str,
    records: Sequence[Mapping[str, object]],
    filtered_events: list[TimelineEvent],
    origins: Sequence[OriginStamp],
    updated_at: str | None,
) -> tuple[list[MemorySnapshotEvent], list[ArtifactSnapshotEvent]]:
    post_activity = _has_post_transfer_activity(filtered_events, origins, updated_at)
    existing_mem_keys = {
        (ev.scope, ev.title) for ev in filtered_events if isinstance(ev, MemorySnapshotEvent)
    }
    existing_mem_bodies = {
        ev.content.strip() for ev in filtered_events if isinstance(ev, MemorySnapshotEvent)
    }
    mem_dir = session_path.parent / "memory"
    sidecar_memories = (
        [
            mem
            for mem in read_claude_memories(claude_home, cwd, session_id, memory_dir=mem_dir)
            if (mem.scope, mem.title) not in existing_mem_keys
            and mem.content.strip() not in existing_mem_bodies
        ]
        if post_activity
        else []
    )

    existing_art_kinds = {
        ev.artifact_kind for ev in filtered_events if isinstance(ev, ArtifactSnapshotEvent)
    }
    existing_art_keys = {
        (ev.artifact_kind, ev.source_relpath)
        for ev in filtered_events
        if isinstance(ev, ArtifactSnapshotEvent)
    }
    existing_art_bodies = {
        (ev.artifact_kind, ev.content.strip())
        for ev in filtered_events
        if isinstance(ev, ArtifactSnapshotEvent)
    }
    sidecar_artifacts = [
        art
        for art in read_claude_todos_and_plans(claude_home, session_id, records)
        if (art.artifact_kind, art.source_relpath) not in existing_art_keys
        and (art.artifact_kind, art.content.strip()) not in existing_art_bodies
        and (post_activity or not origins or art.artifact_kind not in existing_art_kinds)
    ]
    return sidecar_memories, sidecar_artifacts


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
    CanonicalSession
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
        elif rtype == "attachment":
            state.handle_attachment(rec, idx)

    state.attach_unmatched_subagents()
    state.flush_incomplete_tools()

    filtered_events = _dedup_inferred_switches(state.events, state.inferred_switch_ids)
    sidecar_memories, sidecar_artifacts = _merge_claude_sidecars(
        session_path,
        claude_home,
        meta["cwd"],
        session_id,
        cast(Sequence[Mapping[str, object]], records),
        filtered_events,
        state.origins,
        meta["updated_at"],
    )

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
