import json
from collections.abc import Mapping
from pathlib import Path
from typing import Literal, cast

from rehitch.adapters.filesystem import read_bounded_jsonl
from rehitch.adapters.harnesses.codex.memory_io import read_codex_memories
from rehitch.adapters.harnesses.codex.subagent_reader import read_codex_subagents
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent, TodoItem
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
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

_TODO_STATUSES = frozenset({"pending", "in_progress", "completed", "cancelled"})


def _str_opt(val: object) -> str | None:
    return val.strip() if isinstance(val, str) and val.strip() else None


def _extract_response_message_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, Mapping):
                itype = item.get("type")
                if itype in {"input_text", "output_text", "text"} and isinstance(item.get("text"), str):
                    parts.append(item["text"])
        return "\n".join(parts)
    return ""


def _parse_update_plan(
    args_json: str,
    session_id: str,
    rec_idx: int,
    turn_idx: int,
    ts: str | None,
) -> ArtifactSnapshotEvent | None:
    try:
        loaded = json.loads(args_json)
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
        md_lines.append(explanation)
        md_lines.append("")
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


class _CodexParserState:
    def __init__(self, session_id: str, history_mode: str) -> None:
        self.session_id = session_id
        self.history_mode = history_mode
        self.events: list[TimelineEvent] = []
        self.origins: list[OriginStamp] = []
        self.turn_index = -1
        self.current_model: str | None = None
        self.primary_model: str | None = None
        self.current_effort: str | None = None
        self.primary_effort: str | None = None
        self.title: str | None = None
        self.pending_calls: dict[str, tuple[int, str, str, str | None]] = {}
        self.latest_plan: ArtifactSnapshotEvent | None = None
        self.last_msg_pair: tuple[str, str] | None = None
        self.expected_ordinal = 0
        self.inferred_switch_ids: set[int] = set()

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
        if isinstance(ord_val, int) and not isinstance(ord_val, bool):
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
    ) -> None:
        if self.last_msg_pair == (role, raw_text):
            return
        self.last_msg_pair = (role, raw_text)
        origins, embedded, cleaned = extract_embedded_rehitch_items(raw_text)
        if origins and not self.origins:
            self.origins.extend(origins)
        self.events.extend(embedded)
        if not cleaned and (origins or embedded):
            return
        if role == "user":
            if cleaned or raw_text.strip():
                self.turn_index += 1
                self.events.append(
                    UserMessageEvent(
                        text=cleaned,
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

    def _handle_event_text(
        self,
        ptype: object,
        payload: Mapping[str, object],
        rec_idx: int,
        ts: str | None,
    ) -> None:
        raw_msg = payload.get("message")
        if not isinstance(raw_msg, str):
            return
        if ptype == "user_message":
            self._emit_user_or_assistant("user", raw_msg, rec_idx, ts, "event_msg:user_message")
        elif ptype == "agent_message":
            self._emit_user_or_assistant("assistant", raw_msg, rec_idx, ts, "event_msg:agent_message")

    def handle_event_msg(self, payload: Mapping[str, object], rec_idx: int, ts: str | None) -> None:
        ptype = payload.get("type")
        if ptype == "thread_name_updated":
            name = _str_opt(payload.get("thread_name"))
            if name:
                self.title = name
        elif ptype == "task_started":
            self._record_model_or_effort(_str_opt(payload.get("model")), None, rec_idx, ts)
        elif ptype in {"user_message", "agent_message"}:
            self._handle_event_text(ptype, payload, rec_idx, ts)
        elif ptype == "item_completed":
            item = payload.get("item")
            if isinstance(item, Mapping):
                self._handle_paginated_item(item, rec_idx, ts)
        elif ptype == "context_compacted":
            summary = _str_opt(payload.get("summary")) or "Codex context compacted"
            self.events.append(
                CompactionEvent(
                    summary_text=summary,
                    auto=True,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=self._ref(rec_idx, "context_compacted"),
                )
            )

    def _handle_paginated_item(self, item: Mapping[str, object], rec_idx: int, ts: str | None) -> None:
        itype = item.get("type")
        if itype == "UserMessage":
            text = _extract_response_message_text(item.get("content"))
            if text:
                self._emit_user_or_assistant("user", text, rec_idx, ts, "paginated:UserMessage")
        elif itype == "AgentMessage":
            text = _extract_response_message_text(item.get("content"))
            if text:
                self._emit_user_or_assistant("assistant", text, rec_idx, ts, "paginated:AgentMessage")

    def handle_response_item(self, payload: Mapping[str, object], rec_idx: int, ts: str | None) -> None:
        ptype = payload.get("type")
        if ptype == "message":
            role = str(payload.get("role") or "")
            if role in {"user", "assistant"}:
                text = _extract_response_message_text(payload.get("content"))
                if text:
                    self._emit_user_or_assistant(role, text, rec_idx, ts, f"response_item:{role}")
        elif ptype == "reasoning":
            self._handle_reasoning(payload, rec_idx, ts)
        elif ptype in {"function_call", "custom_tool_call"}:
            cid = str(payload.get("call_id") or f"call_{rec_idx}")
            name = str(payload.get("name") or "tool")
            raw_args = payload.get("arguments") if "arguments" in payload else payload.get("input", "{}")
            args_str = raw_args if isinstance(raw_args, str) else json.dumps(raw_args, ensure_ascii=False)
            self.pending_calls[cid] = (max(0, self.turn_index), name, args_str, ts)
            if name == "update_plan":
                plan = _parse_update_plan(args_str, self.session_id, rec_idx, max(0, self.turn_index), ts)
                if plan is not None:
                    self.latest_plan = plan
        elif ptype in {"function_call_output", "custom_tool_call_output"}:
            self._pair_function_output(payload, rec_idx, ts)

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

    def _pair_function_output(self, payload: Mapping[str, object], rec_idx: int, ts: str | None) -> None:
        cid = str(payload.get("call_id") or f"call_{rec_idx}")
        t_idx, raw_name, args_str, call_ts = self.pending_calls.pop(
            cid, (max(0, self.turn_index), "unknown_tool", "{}", ts)
        )
        raw_out = payload.get("output")
        out_str = raw_out if isinstance(raw_out, str) else json.dumps(raw_out, ensure_ascii=False)
        src_harness, decoded_name, clean_out = decode_tool_name(raw_name, "codex", out_str)
        is_error = bool(payload.get("is_error", False))
        self.events.append(
            ToolExchangeEvent(
                call_id=cid,
                tool_name=decoded_name,
                source_harness=src_harness,
                arguments_json=args_str,
                output_text=clean_out,
                is_error=is_error,
                timestamp=call_ts,
                completed_at=ts,
                turn_index=t_idx,
                provenance=self._ref(rec_idx, "function_call_output", cid),
            )
        )

    def flush_incomplete_calls(self) -> None:
        for cid, (t_idx, raw_name, args_str, ts) in self.pending_calls.items():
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
                _str_opt(payload.get("effort")) or _str_opt(payload.get("reasoning_effort")),
                idx,
                ts,
            )
        elif rtype == "event_msg":
            self.handle_event_msg(payload, idx, ts)
        elif rtype == "response_item":
            self.handle_response_item(payload, idx, ts)
        elif rtype == "compacted":
            summary = _str_opt(payload.get("message")) or "Codex context compacted"
            self.events.append(
                CompactionEvent(
                    summary_text=summary,
                    auto=True,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=self._ref(idx, "compacted"),
                )
            )


def _read_session_header(
    records: list[dict[str, object]], path: Path
) -> dict[str, str | None]:
    info: dict[str, str | None] = {
        "session_id": path.stem.split("-")[-1] if "-" in path.stem else path.stem,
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
    session : CanonicalSession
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
    session_id = info["session_id"] or rollout_path.stem
    history_mode = info["history_mode"] or "legacy"
    parser = _CodexParserState(session_id=session_id, history_mode=history_mode)

    for idx, rec in enumerate(records):
        parser.process_record(rec, idx)

    parser.flush_incomplete_calls()

    explicit_switches = {
        (ev.switch_type, ev.new_value)
        for ev in parser.events
        if isinstance(ev, StateSwitchEvent) and id(ev) not in parser.inferred_switch_ids
    }
    filtered_events = [
        ev
        for ev in parser.events
        if not (
            isinstance(ev, StateSwitchEvent)
            and id(ev) in parser.inferred_switch_ids
            and (ev.switch_type, ev.new_value) in explicit_switches
        )
    ]

    existing_art_kinds = {
        ev.artifact_kind for ev in filtered_events if isinstance(ev, ArtifactSnapshotEvent)
    }
    existing_art_keys = {
        (ev.artifact_kind, ev.source_relpath)
        for ev in filtered_events
        if isinstance(ev, ArtifactSnapshotEvent)
    }
    if (
        parser.latest_plan is not None
        and ("plan", "update_plan") not in existing_art_keys
        and (not parser.origins or "plan" not in existing_art_kinds)
    ):
        filtered_events.append(parser.latest_plan)

    existing_sub_ids = {ev.subagent_id for ev in filtered_events if isinstance(ev, SubagentRunEvent)}
    filtered_events.extend(
        sub.model_copy(update={"turn_index": max(0, parser.turn_index)})
        for sub in read_codex_subagents(rollout_path, parent_session_id=session_id)
        if sub.subagent_id not in existing_sub_ids
    )

    existing_mem_keys = {
        (ev.scope, ev.title) for ev in filtered_events if isinstance(ev, MemorySnapshotEvent)
    }
    sidecar_memories = (
        []
        if parser.origins
        else [
            mem
            for mem in read_codex_memories(codex_home, info["cwd"], session_id)
            if (mem.scope, mem.title) not in existing_mem_keys
        ]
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
