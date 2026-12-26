import json
import re
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from rehitch.adapters.filesystem import read_bounded_jsonl
from rehitch.adapters.harnesses.codex.memory_io import read_codex_memories
from rehitch.adapters.harnesses.codex.subagent_reader import read_codex_subagents
from rehitch.core.json_text import load_json
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent, TodoItem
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

_TODO_STATUSES = frozenset({"pending", "in_progress", "completed", "cancelled"})
_UUID_SUFFIX_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$")
_DATA_URI_RE = re.compile(r"^data:([^;]+);base64,(.+)$", re.DOTALL)
_TOOL_ERROR_MARKER = "[rehitch-tool-error]"
# Codex's own delimiter between context and request. It titles a session with what follows and hides the rest.
REQUEST_HEADING = "## My request for Codex:"
_RUN_STATUSES: dict[str, Literal["completed", "failed", "killed"]] = {
    "completed": "completed",
    "errored": "failed",
    "shutdown": "killed",
}
_NOTIFICATION_RE = re.compile(r"\s*<subagent_notification>(.*)</subagent_notification>\s*", re.DOTALL)
_BOILERPLATE_PREFIXES = (
    "<environment_context>",
    "<permissions instructions>",
    "<INSTRUCTIONS>",
    "<collaboration_mode>",
    "# AGENTS.md instructions",
)
_SPAWN_TOOL_NAMES = frozenset({"spawn_agent", "collaboration.spawn_agent"})
_WAIT_TOOL_NAMES = frozenset({"wait_agent", "collaboration.wait_agent"})


def _str_opt(val: object) -> str | None:
    return val.strip() if isinstance(val, str) and val.strip() else None


def _extract_stem_uuid(stem: str) -> str:
    match = _UUID_SUFFIX_RE.search(stem)
    return match.group(1).lower() if match is not None else stem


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


def _load_mapping(text: str) -> Mapping[str, object]:
    try:
        loaded = load_json(text)
    except ValueError:
        return {}
    return loaded if isinstance(loaded, Mapping) else {}


def _is_codex_boilerplate(text: str) -> bool:
    stripped = text.strip()
    if not stripped or "<rehitch-origin" in stripped or "<rehitch-event" in stripped:
        return False
    return stripped.startswith(_BOILERPLATE_PREFIXES)


def _parse_data_uri_file(raw_url: object) -> MediaAttachment | None:
    if not isinstance(raw_url, str):
        return None
    m = _DATA_URI_RE.match(raw_url.strip())
    if m is None:
        return None
    return MediaAttachment(mime_type=m.group(1).strip(), base64_data=m.group(2).strip())


def _extract_response_content(content: object) -> tuple[str, tuple[MediaAttachment, ...]]:
    if isinstance(content, str):
        return content, ()
    if not isinstance(content, list):
        return "", ()
    parts: list[str] = []
    images: list[MediaAttachment] = []
    for item in content:
        if not isinstance(item, Mapping):
            continue
        itype = item.get("type")
        if itype in {"input_text", "output_text", "text", "Text"} and isinstance(item.get("text"), str):
            parts.append(item["text"])
        elif itype in {"input_image", "image", "input_audio"}:
            found = _parse_data_uri_file(item.get("image_url") or item.get("audio_url") or item.get("url"))
            if found is None:
                parts.append(file_note(str(itype).removeprefix("input_"), "its content is not in the session"))
            else:
                images.append(found)
    return "\n".join(parts), tuple(images)


def _canonical_codex_args(raw_args: object) -> str:
    if isinstance(raw_args, str):
        stripped = raw_args.strip()
        if stripped:
            try:
                load_json(stripped)
            except ValueError:
                return json.dumps({"raw_input": raw_args}, ensure_ascii=False, separators=(",", ":"))
            return raw_args
        return "{}"
    if isinstance(raw_args, Mapping):
        return json.dumps(dict(raw_args), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return json.dumps({"raw_input": str(raw_args)}, ensure_ascii=False, separators=(",", ":"))


def _extract_archive_path(summary: str) -> str | None:
    for line in summary.splitlines():
        stripped = line.strip()
        if stripped.startswith("Archive: "):
            val = stripped.removeprefix("Archive: ").strip()
            if val:
                return val
    return None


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


def _parse_update_plan(
    args_json: str,
    session_id: str,
    rec_idx: int,
    turn_idx: int,
    ts: str | None,
) -> ArtifactSnapshotEvent | None:
    try:
        loaded = load_json(args_json)
    except ValueError:
        return None
    if not isinstance(loaded, Mapping):
        return None
    raw_plan = loaded.get("plan")
    if not isinstance(raw_plan, list):
        return None
    items: list[TodoItem] = []
    md_lines: list[str] = []
    explanation = _str_opt(loaded.get("explanation"))
    if explanation:
        md_lines.extend([explanation, ""])
    for idx, step in enumerate(raw_plan, 1):
        if not isinstance(step, Mapping):
            continue
        text = str(step.get("step") or "").strip()
        raw_status = str(step.get("status") or "pending")
        status = cast(
            Literal["pending", "in_progress", "completed", "cancelled"],
            raw_status if raw_status in _TODO_STATUSES else "pending",
        )
        if text:
            items.append(TodoItem(item_id=f"plan-{idx}", content=text, status=status))
            md_lines.append(f"- [{status}] {text}")
    if not items:
        return None
    return ArtifactSnapshotEvent(
        artifact_kind="plan",
        title="Codex Plan",
        source_relpath="update_plan",
        content="\n".join(md_lines),
        todo_items=tuple(items),
        timestamp=ts,
        turn_index=turn_idx,
        provenance=ProvenanceRef(
            source_harness="codex",
            source_session_id=session_id,
            record_index=rec_idx,
            native_record_type="update_plan",
        ),
    )


def _extract_effort_from_turn_context(payload: Mapping[str, object]) -> str | None:
    direct = _str_opt(payload.get("effort")) or _str_opt(payload.get("reasoning_effort"))
    if direct:
        return direct
    collab = payload.get("collaboration_mode")
    if isinstance(collab, Mapping):
        settings = collab.get("settings")
        if isinstance(settings, Mapping):
            return _str_opt(settings.get("reasoning_effort"))
    return None


def _extract_spawn_agent_id(raw_out: str) -> str | None:
    try:
        loaded = load_json(raw_out)
    except ValueError:
        loaded = None
    if isinstance(loaded, Mapping):
        for key in ("agent_id", "thread_id", "session_id", "id"):
            val = _str_opt(loaded.get(key))
            if val:
                return val
    return None


def _decode_tool_output(raw_out: object) -> tuple[str, tuple[MediaAttachment, ...]]:
    if isinstance(raw_out, str):
        return raw_out, ()
    if isinstance(raw_out, list):
        return _extract_response_content(raw_out)
    return json.dumps(raw_out, ensure_ascii=False), ()


def _strip_error_marker(text: str, explicit_flag: bool) -> tuple[str, bool]:
    if text == _TOOL_ERROR_MARKER:
        return "", True
    if text.startswith(f"{_TOOL_ERROR_MARKER}\n"):
        return text.removeprefix(f"{_TOOL_ERROR_MARKER}\n"), True
    return text, explicit_flag


class _CodexParserState:
    def __init__(self, session_id: str, history_mode: str) -> None:
        self.session_id = session_id
        self.history_mode = history_mode
        self.events: list[TimelineEvent] = []
        self.origins: list[OriginStamp] = []
        self.turn_index = -1
        self.turn_timestamps: list[tuple[int, float]] = []
        self.current_model: str | None = None
        self.primary_model: str | None = None
        self.current_effort: str | None = None
        self.primary_effort: str | None = None
        self.title: str | None = None
        self.pending_calls: dict[str, tuple[int, str, str, str | None, int]] = {}
        self.latest_plan: tuple[int, ArtifactSnapshotEvent] | None = None
        self.last_msg_pair: tuple[str, str, str] | None = None
        self.expected_ordinal = 0
        self.inferred_switch_ids: set[int] = set()
        self.spawned_agents: dict[str, dict[str, object]] = {}

    def _ref(self, rec_idx: int, rtype: str, native_id: str | None = None) -> ProvenanceRef:
        return ProvenanceRef(
            source_harness="codex",
            source_session_id=self.session_id,
            record_index=rec_idx,
            native_record_type=rtype,
            native_id=native_id,
        )

    def _validate_ordinal(self, rec: Mapping[str, object], payload: Mapping[str, object]) -> None:
        if self.history_mode != "paginated":
            return
        ord_val = rec.get("ordinal") if "ordinal" in rec else payload.get("ordinal")
        if not isinstance(ord_val, int) or isinstance(ord_val, bool):
            raise CorruptSessionError(
                f"Missing or non-integer Codex paginated ordinal at expected index {self.expected_ordinal}."
            )
        if ord_val != self.expected_ordinal:
            raise CorruptSessionError(
                f"Non-contiguous Codex paginated ordinal: expected {self.expected_ordinal}, got {ord_val}."
            )
        self.expected_ordinal += 1

    def _record_model_or_effort(self, model: str | None, effort: str | None, rec_idx: int, ts: str | None) -> None:
        if model:
            if self.primary_model is None:
                self.primary_model = model
            if self.current_model is not None and model != self.current_model:
                self.last_msg_pair = None
                sw = StateSwitchEvent(
                    switch_type="model",
                    previous_value=self.current_model,
                    new_value=model,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=self._ref(rec_idx, "turn_context"),
                )
                self.inferred_switch_ids.add(id(sw))
                self.events.append(sw)
            self.current_model = model
        if effort:
            if self.primary_effort is None:
                self.primary_effort = effort
            if self.current_effort is not None and effort != self.current_effort:
                self.last_msg_pair = None
                sw = StateSwitchEvent(
                    switch_type="reasoning_effort",
                    previous_value=self.current_effort,
                    new_value=effort,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=self._ref(rec_idx, "turn_context"),
                )
                self.inferred_switch_ids.add(id(sw))
                self.events.append(sw)
            self.current_effort = effort

    def _emit_user_or_assistant(
        self,
        role: str,
        raw_text: str,
        rec_idx: int,
        ts: str | None,
        source_kind: str,
        attachments: tuple[MediaAttachment, ...] = (),
    ) -> None:
        source_family = source_kind.split(":", 1)[0]
        if (
            not attachments
            and self.last_msg_pair is not None
            and self.last_msg_pair[0] == role
            and self.last_msg_pair[1] == raw_text
            and self.last_msg_pair[2] != source_family
        ):
            self.last_msg_pair = None
            return
        if (
            attachments
            and self.last_msg_pair is not None
            and self.last_msg_pair[0] == role
            and self.last_msg_pair[1] == raw_text
            and self.last_msg_pair[2] != source_family
        ):
            if self._attach_media_to_last_user(attachments):
                self.last_msg_pair = None
                return
        origins, leading, trailing, cleaned = _split_embedded_around_prose(raw_text)
        if origins and not self.origins:
            self.origins.extend(origins)
        if role == "user" and (origins or leading):
            cleaned = cleaned.removeprefix(f"{REQUEST_HEADING}\n")
        self.events.extend(leading)
        emitted_msg = False
        if cleaned or attachments or (not origins and not leading and not trailing and raw_text.strip()):
            self._append_message_event(role, cleaned, attachments, rec_idx, ts, source_kind)
            emitted_msg = True
        self.events.extend(trailing)
        self.last_msg_pair = (role, raw_text, source_family) if emitted_msg else None

    def _attach_media_to_last_user(self, attachments: tuple[MediaAttachment, ...]) -> bool:
        for idx in range(len(self.events) - 1, -1, -1):
            ev = self.events[idx]
            if isinstance(ev, UserMessageEvent):
                self.events[idx] = ev.model_copy(update={"attachments": (*ev.attachments, *attachments)})
                return True
        return False

    def _append_message_event(
        self,
        role: str,
        cleaned: str,
        attachments: tuple[MediaAttachment, ...],
        rec_idx: int,
        ts: str | None,
        source_kind: str,
    ) -> None:
        if role == "user":
            self.turn_index += 1
            if epoch := _parse_iso_epoch(ts):
                self.turn_timestamps.append((self.turn_index, epoch))
            self.events.append(
                UserMessageEvent(
                    text=cleaned,
                    attachments=attachments,
                    timestamp=ts,
                    turn_index=self.turn_index,
                    provenance=self._ref(rec_idx, source_kind),
                )
            )
        elif cleaned:
            self.events.append(
                AssistantMessageEvent(
                    text=cleaned,
                    model=self.current_model,
                    reasoning_effort=self.current_effort,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=self._ref(rec_idx, source_kind),
                )
            )

    def _record_compaction(self, summary: str, rec_idx: int, ts: str | None, rtype: str) -> None:
        self.last_msg_pair = None
        turn_idx = max(0, self.turn_index)
        archive_path = _extract_archive_path(summary)
        if self.events and isinstance(self.events[-1], CompactionEvent) and self.events[-1].turn_index == turn_idx:
            prev = self.events[-1]
            better_summary = summary if len(summary) > len(prev.summary_text) else prev.summary_text
            self.events[-1] = CompactionEvent.model_validate(
                {
                    **dict(prev),
                    "summary_text": better_summary,
                    "archive_path": archive_path or prev.archive_path,
                }
            )
            return
        self.events.append(
            CompactionEvent(
                summary_text=summary,
                archive_path=archive_path,
                auto=True,
                timestamp=ts,
                turn_index=turn_idx,
                provenance=self._ref(rec_idx, rtype),
            )
        )

    def handle_event_msg(self, payload: Mapping[str, object], rec_idx: int, ts: str | None) -> None:
        ptype = payload.get("type")
        if ptype == "thread_name_updated":
            if name := _str_opt(payload.get("thread_name")):
                self.title = name
        elif ptype == "task_started":
            self._record_model_or_effort(_str_opt(payload.get("model")), None, rec_idx, ts)
        elif ptype in {"user_message", "agent_message"}:
            raw_msg = payload.get("message")
            if isinstance(raw_msg, str):
                role = "user" if ptype == "user_message" else "assistant"
                self._emit_user_or_assistant(role, raw_msg, rec_idx, ts, f"event_msg:{ptype}")
        elif ptype == "item_completed":
            item = payload.get("item")
            if isinstance(item, Mapping):
                self._handle_paginated_item(item, rec_idx, ts)
        elif ptype == "context_compacted":
            summary = _str_opt(payload.get("summary")) or "Codex context compacted"
            self._record_compaction(summary, rec_idx, ts, "context_compacted")

    def _handle_paginated_item(self, item: Mapping[str, object], rec_idx: int, ts: str | None) -> None:
        itype = item.get("type")
        text, imgs = _extract_response_content(item.get("content"))
        if not text and isinstance(item.get("text"), str):
            text = str(item["text"])
        if itype == "UserMessage" and (text or imgs):
            self._emit_user_or_assistant("user", text, rec_idx, ts, "paginated:UserMessage", imgs)
        elif itype == "AgentMessage" and text:
            self._emit_user_or_assistant("assistant", text, rec_idx, ts, "paginated:AgentMessage")

    def handle_response_item(self, payload: Mapping[str, object], rec_idx: int, ts: str | None) -> None:
        ptype = payload.get("type")
        if ptype == "message":
            role = str(payload.get("role") or "")
            if role in {"user", "assistant"}:
                text, imgs = _extract_response_content(payload.get("content"))
                if role == "user" and not imgs and (_is_codex_boilerplate(text) or self._absorb_run_notice(text, ts)):
                    return
                if text or imgs:
                    self._emit_user_or_assistant(role, text, rec_idx, ts, f"response_item:{role}", imgs)
        elif ptype == "reasoning":
            self.last_msg_pair = None
            self._handle_reasoning(payload, rec_idx, ts)
        elif ptype in {"function_call", "custom_tool_call"}:
            self.last_msg_pair = None
            self._handle_tool_call(payload, rec_idx, ts)
        elif ptype in {"function_call_output", "custom_tool_call_output"}:
            self.last_msg_pair = None
            self._pair_function_output(payload, rec_idx, ts)

    def _handle_tool_call(self, payload: Mapping[str, object], rec_idx: int, ts: str | None) -> None:
        cid = str(payload.get("call_id") or f"call_{rec_idx}")
        name = str(payload.get("name") or "tool")
        raw_args = payload.get("arguments") if "arguments" in payload else payload.get("input", "{}")
        args_str = _canonical_codex_args(raw_args)
        turn_idx = max(0, self.turn_index)
        self.pending_calls[cid] = (turn_idx, name, args_str, ts, len(self.events))
        if name == "update_plan":
            plan = _parse_update_plan(args_str, self.session_id, rec_idx, turn_idx, ts)
            if plan is not None:
                self.latest_plan = (len(self.events), plan)

    def _handle_reasoning(self, payload: Mapping[str, object], rec_idx: int, ts: str | None) -> None:
        summary_list = payload.get("summary")
        texts: list[str] = []
        if isinstance(summary_list, list):
            texts.extend(
                entry["text"]
                for entry in summary_list
                if isinstance(entry, Mapping) and isinstance(entry.get("text"), str)
            )
        self.events.append(
            ReasoningSummaryEvent(
                summary_text="\n".join(texts).strip(),
                opaque_signature_omitted=bool(payload.get("encrypted_content")),
                model=self.current_model,
                timestamp=ts,
                turn_index=max(0, self.turn_index),
                provenance=self._ref(rec_idx, "reasoning"),
            )
        )

    def _track_collaboration(
        self,
        tool_name: str,
        args_str: str,
        out_str: str,
        turn_idx: int,
        ts: str | None,
    ) -> None:
        if tool_name in _SPAWN_TOOL_NAMES:
            aid = _extract_spawn_agent_id(out_str)
            if aid:
                try:
                    args_map = load_json(args_str)
                except ValueError:
                    args_map = {}
                prompt = str(args_map.get("message") or args_map.get("prompt") or "") if isinstance(args_map, Mapping) else ""
                role = str(args_map.get("agent_type") or args_map.get("role") or "") if isinstance(args_map, Mapping) else ""
                self.spawned_agents[aid] = {
                    "turn_index": turn_idx,
                    "prompt": prompt,
                    "role": role,
                    "timestamp": ts,
                }
        elif tool_name in _WAIT_TOOL_NAMES:
            states = _load_mapping(out_str).get("status")
            for aid, state in states.items() if isinstance(states, Mapping) else ():
                self._note_run_state(str(aid), state, ts)

    def _absorb_run_notice(self, text: str, ts: str | None) -> bool:
        # Codex puts this notice into the conversation under the role of the user.
        notice = _NOTIFICATION_RE.fullmatch(text)
        content = _load_mapping(notice[1]) if notice is not None else {}
        agent_id = str(content.get("agent_path"))
        if agent_id not in self.spawned_agents:
            return False
        self._note_run_state(agent_id, content.get("status"), ts)
        return True

    def _note_run_state(self, agent_id: str, state: object, ts: str | None) -> None:
        run = self.spawned_agents.get(agent_id)
        if run is None:
            return
        # Codex writes a state as its name, or as the name together with the last message or the error.
        name, text = next(iter(state.items()), ("", None)) if isinstance(state, Mapping) else (state, None)
        if name in ("shutdown", "not_found") and run.get("status") in ("completed", "failed"):
            # Closing a run that had ended takes nothing back.
            return
        run["status"] = _RUN_STATUSES.get(str(name), "interrupted")
        run["completed_at"] = ts
        if isinstance(text, str) and text:
            run["output"] = text

    def _pair_function_output(self, payload: Mapping[str, object], rec_idx: int, ts: str | None) -> None:
        cid = str(payload.get("call_id") or f"call_{rec_idx}")
        t_idx, raw_name, args_str, call_ts, _ = self.pending_calls.pop(
            cid, (max(0, self.turn_index), "unknown_tool", "{}", ts, len(self.events))
        )
        out_str, out_imgs = _decode_tool_output(payload.get("output"))
        src_harness, decoded_name, clean_out = decode_tool_name(raw_name, "codex", out_str)
        clean_out, is_error = _strip_error_marker(clean_out, bool(payload.get("is_error", False)))
        self.events.append(
            ToolExchangeEvent(
                call_id=cid,
                tool_name=decoded_name,
                source_harness=src_harness,
                arguments_json=args_str,
                output_text=clean_out,
                output_attachments=out_imgs,
                is_error=is_error,
                timestamp=call_ts,
                completed_at=ts,
                turn_index=t_idx,
                provenance=self._ref(rec_idx, "function_call_output", cid),
            )
        )
        self._track_collaboration(decoded_name, args_str, clean_out, t_idx, ts)

    def _turn_index_for_timestamp(self, ts: str | None) -> int:
        epoch = _parse_iso_epoch(ts)
        if epoch is None or not self.turn_timestamps:
            return max(0, self.turn_index)
        chosen = self.turn_timestamps[0][0]
        for turn_idx, turn_epoch in self.turn_timestamps:
            if turn_epoch <= epoch:
                chosen = turn_idx
        return chosen

    def attach_subagents(self, sibling_subagents: Sequence[SubagentRunEvent]) -> None:
        existing_ids = {ev.subagent_id for ev in self.events if isinstance(ev, SubagentRunEvent)}
        seen_ids = set(existing_ids)
        for sub in sibling_subagents:
            if sub.subagent_id in seen_ids:
                continue
            seen_ids.add(sub.subagent_id)
            meta = self.spawned_agents.get(sub.subagent_id)
            raw_turn = meta.get("turn_index") if meta is not None else None
            t_idx = (
                raw_turn
                if isinstance(raw_turn, int)
                else self._turn_index_for_timestamp(sub.timestamp)
            )
            self.events.append(sub.model_copy(update={"turn_index": t_idx}))
        for aid, meta in self.spawned_agents.items():
            if aid in seen_ids:
                continue
            seen_ids.add(aid)
            raw_t = meta.get("turn_index")
            t_idx = raw_t if isinstance(raw_t, int) else max(0, self.turn_index)
            out_val = meta.get("output")
            role_val = meta.get("role")
            self.events.append(
                SubagentRunEvent(
                    subagent_id=aid,
                    role_or_name=str(role_val) if isinstance(role_val, str) and role_val else f"codex-subagent:{aid[:8]}",
                    prompt=str(meta.get("prompt") or "(delegated subagent task)"),
                    status=cast(Literal["completed", "failed", "killed", "interrupted"], meta.get("status", "interrupted")),
                    final_output=str(out_val) if isinstance(out_val, str) and out_val else "(no assistant output recorded)",
                    timestamp=str(meta["timestamp"]) if isinstance(meta.get("timestamp"), str) else None,
                    completed_at=str(meta["completed_at"]) if isinstance(meta.get("completed_at"), str) else None,
                    turn_index=t_idx,
                    provenance=self._ref(0, "collaboration_subagent", aid),
                )
            )

    def flush_incomplete_calls(self) -> None:
        last_turn = max(0, self.turn_index)
        trailing: list[tuple[str, int, str, str, str | None]] = []
        orphans: list[tuple[int, ToolExchangeEvent]] = []
        for cid, (t_idx, raw_name, args_str, ts, ev_pos) in self.pending_calls.items():
            src_harness, decoded_name, _ = decode_tool_name(raw_name, "codex")
            has_later = any(
                isinstance(ev, (UserMessageEvent, AssistantMessageEvent)) and ev.turn_index > t_idx
                for ev in self.events[ev_pos:]
            )
            if t_idx < last_turn or has_later:
                orphans.append(
                    (
                        ev_pos,
                        ToolExchangeEvent(
                            call_id=cid,
                            tool_name=decoded_name,
                            source_harness=src_harness,
                            arguments_json=args_str,
                            output_text="",
                            is_error=True,
                            timestamp=ts,
                            turn_index=t_idx,
                            provenance=ProvenanceRef(
                                source_harness="codex",
                                source_session_id=self.session_id,
                                record_index=0,
                                native_record_type="unmatched_tool_call",
                                native_id=cid,
                            ),
                        ),
                    )
                )
            else:
                trailing.append((cid, t_idx, raw_name, args_str, ts))
        for offset, (pos, ev) in enumerate(sorted(orphans, key=lambda item: item[0])):
            self.events.insert(pos + offset, ev)
        for cid, t_idx, raw_name, args_str, ts in trailing:
            src_harness, decoded_name, _ = decode_tool_name(raw_name, "codex")
            self.events.append(
                ToolExchangeEvent(
                    call_id=cid,
                    tool_name=decoded_name,
                    source_harness=src_harness,
                    arguments_json=args_str,
                    output_text="",
                    is_error=True,
                    timestamp=ts,
                    turn_index=t_idx,
                    provenance=ProvenanceRef(
                        source_harness="codex",
                        source_session_id=self.session_id,
                        record_index=0,
                        native_record_type="incomplete_tool_call",
                        native_id=cid,
                    ),
                )
            )
        self.pending_calls.clear()

    def process_record(self, rec: Mapping[str, object], idx: int) -> None:
        rtype = rec.get("type")
        raw_payload = rec.get("payload")
        payload: Mapping[str, object] = raw_payload if isinstance(raw_payload, Mapping) else {}
        ts = _str_opt(rec.get("timestamp"))
        self._validate_ordinal(rec, payload)
        if rtype == "turn_context":
            self._record_model_or_effort(
                _str_opt(payload.get("model")),
                _extract_effort_from_turn_context(payload),
                idx,
                ts,
            )
        elif rtype == "event_msg":
            self.handle_event_msg(payload, idx, ts)
        elif rtype == "response_item":
            self.handle_response_item(payload, idx, ts)
        elif rtype == "compacted":
            summary = _str_opt(payload.get("message")) or "Codex context compacted"
            self._record_compaction(summary, idx, ts, "compacted")


def _read_session_header(records: list[dict[str, object]], path: Path) -> dict[str, str | None]:
    info: dict[str, str | None] = {
        "session_id": _extract_stem_uuid(path.stem),
        "cwd": None,
        "cli_version": None,
        "provider": "openai",
        "history_mode": "legacy",
        "started_at": None,
        "updated_at": None,
        "git_branch": None,
    }
    for rec in records:
        if ts := _str_opt(rec.get("timestamp")):
            info["started_at"] = info["started_at"] or ts
            info["updated_at"] = ts
        if rec.get("type") == "session_meta":
            payload = rec.get("payload")
            if isinstance(payload, Mapping):
                info["session_id"] = _str_opt(payload.get("session_id")) or _str_opt(payload.get("id")) or info["session_id"]
                info["cwd"] = _str_opt(payload.get("cwd")) or info["cwd"]
                info["cli_version"] = _str_opt(payload.get("cli_version")) or info["cli_version"]
                info["provider"] = _str_opt(payload.get("model_provider")) or info["provider"]
                info["history_mode"] = _str_opt(payload.get("history_mode")) or info["history_mode"]
                git_obj = payload.get("git")
                if isinstance(git_obj, Mapping):
                    info["git_branch"] = _str_opt(git_obj.get("branch")) or info["git_branch"]
    return info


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


def read_codex_session(
    rollout_path: Path,
    codex_home: Path,
    max_source_bytes: int = 268_435_456,
    max_record_bytes: int = 67_108_864,
    max_records: int = 100_000,
) -> CanonicalSession:

    """

    Parse a Codex `legacy` or `paginated` rollout JSONL transcript into a `CanonicalSession`.


    Parameters
    ----------
    rollout_path : Path
        Filesystem path to `<codex_home>/sessions/.../rollout-*.jsonl`.
    codex_home : Path
        Root Codex configuration directory (`~/.codex`).
    max_source_bytes : int
        Maximum rollout transcript file size permitted.
    max_record_bytes : int
        Maximum UTF-8 byte length permitted per rollout JSONL record.
    max_records : int
        Maximum records parsed from one Codex rollout.


    Returns
    -------
    CanonicalSession
        Ordered domain session with model/effort switches, reasoning summaries, plans, and memories.


    Raises
    ------
    CorruptSessionError
        When the rollout is empty, malformed, or violates paginated ordinal continuity.

    """

    records, sha256 = read_bounded_jsonl(
        rollout_path,
        max_source_bytes=max_source_bytes,
        max_record_bytes=max_record_bytes,
        max_records=max_records,
    )
    if not records:
        raise CorruptSessionError(f"Empty Codex rollout transcript: {rollout_path}")

    info = _read_session_header(records, rollout_path)
    session_id = info["session_id"] or _extract_stem_uuid(rollout_path.stem)
    history_mode = info["history_mode"] or "legacy"
    parser = _CodexParserState(session_id=session_id, history_mode=history_mode)

    for idx, rec in enumerate(records):
        parser.process_record(rec, idx)

    sibling_subs = read_codex_subagents(rollout_path, parent_session_id=session_id)
    parser.attach_subagents(sibling_subs)

    filtered_events = _dedup_inferred_switches(parser.events, parser.inferred_switch_ids)
    post_activity = _has_post_transfer_activity(filtered_events, parser.origins, info["updated_at"])

    if parser.latest_plan is not None:
        plan_pos, plan_ev = parser.latest_plan
        existing_art_kinds = {ev.artifact_kind for ev in filtered_events if isinstance(ev, ArtifactSnapshotEvent)}
        existing_art_keys = {
            (ev.artifact_kind, ev.source_relpath) for ev in filtered_events if isinstance(ev, ArtifactSnapshotEvent)
        }
        existing_art_bodies = {
            (ev.artifact_kind, ev.content.strip()) for ev in filtered_events if isinstance(ev, ArtifactSnapshotEvent)
        }
        if (
            ("plan", "update_plan") not in existing_art_keys
            and ("plan", plan_ev.content.strip()) not in existing_art_bodies
            and (post_activity or not parser.origins or "plan" not in existing_art_kinds)
        ):
            filtered_events.insert(min(plan_pos, len(filtered_events)), plan_ev)

    parser.events = filtered_events
    parser.flush_incomplete_calls()
    filtered_events = parser.events

    existing_mem_keys = {(ev.scope, ev.title) for ev in filtered_events if isinstance(ev, MemorySnapshotEvent)}
    existing_mem_bodies = {ev.content.strip() for ev in filtered_events if isinstance(ev, MemorySnapshotEvent)}
    sidecar_memories = (
        [
            mem
            for mem in read_codex_memories(codex_home, info["cwd"], session_id)
            if (mem.scope, mem.title) not in existing_mem_keys
            and mem.content.strip() not in existing_mem_bodies
        ]
        if post_activity
        else []
    )

    all_events: tuple[TimelineEvent, ...] = (*sidecar_memories, *filtered_events)
    return CanonicalSession(
        session_id=session_id,
        source_harness="codex",
        source_path=str(rollout_path),
        source_sha256=sha256,
        cwd=info["cwd"],
        title=parser.title,
        started_at=info["started_at"],
        updated_at=info["updated_at"],
        cli_version=info["cli_version"],
        primary_model=parser.primary_model,
        primary_provider=info["provider"],
        reasoning_effort=parser.primary_effort,
        git_branch=info["git_branch"],
        origin_chain=tuple(parser.origins),
        events=all_events,
        raw_record_count=len(records),
    )
