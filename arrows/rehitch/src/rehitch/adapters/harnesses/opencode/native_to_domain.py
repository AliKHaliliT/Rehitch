import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Literal

from rehitch.adapters.filesystem import read_bounded_bytes
from rehitch.adapters.harnesses.opencode.timestamps import epoch_ms_to_iso
from rehitch.core.json_text import load_json
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    MediaAttachment,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    SubagentStepSummary,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.provenance import OriginStamp, ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.formatting import decode_tool_name, extract_embedded_rehitch_items
from rehitch.services.normalization import file_note

_SIGNATURE_KEYS = ("native", "providerState", "providerResultState", "encrypted", "signature", "thoughtSignature")
_ARCHIVE_LINE_RE = re.compile(r"(?:^|\n)(?:Full transcript archive|Archive):\s*(.+)")
_SUBAGENT_REPORT_RE = re.compile(r"\s*<background-result\b[^>]*\bkind=\"subagent\"")
_CONTROL_TYPES = frozenset(
    {"compaction", "model-switched", "agent-switched", "location-switched", "shell", "synthetic", "skill"}
)
_INCOMPLETE_STATUSES = frozenset({"pending", "running", "streaming"})
_OUTCOMES: dict[str, Literal["completed", "failed", "interrupted"]] = {
    "succeeded": "completed",
    "failed": "failed",
    "interrupted": "interrupted",
}


def _as_map(value: object) -> Mapping[str, object]:
    return value if isinstance(value, Mapping) else {}


def _as_list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _location_path(loc: object) -> str | None:
    if isinstance(loc, Mapping):
        loc = loc.get("directory") or loc.get("path")
    if isinstance(loc, str) and loc.strip():
        return loc.strip()
    return None


def _model_ref(raw: object) -> tuple[str | None, str | None]:
    if not isinstance(raw, Mapping):
        return None, None
    mid = raw.get("id") or raw.get("modelID")
    pid = raw.get("providerID") or raw.get("provider")
    return (
        str(mid).strip() if isinstance(mid, str) and mid.strip() else None,
        str(pid).strip() if isinstance(pid, str) and pid.strip() else None,
    )


def _has_opaque_state(mapping: Mapping[str, object]) -> bool:
    for key in _SIGNATURE_KEYS:
        if key in mapping and mapping[key]:
            return True
    state = mapping.get("state")
    if isinstance(state, Mapping):
        return any(k in state and bool(state[k]) for k in _SIGNATURE_KEYS)
    return False


def _canonical_args(raw: object) -> str:
    if isinstance(raw, dict):
        return json.dumps(raw, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    if isinstance(raw, str):
        try:
            loaded = load_json(raw)
            if isinstance(loaded, dict):
                return json.dumps(loaded, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        except json.JSONDecodeError:
            pass
        return json.dumps({"raw_input": raw}, ensure_ascii=False, separators=(",", ":"))
    return json.dumps({"raw_input": str(raw)}, ensure_ascii=False, separators=(",", ":"))


def _split_files(entries: Sequence[object]) -> tuple[tuple[MediaAttachment, ...], list[str]]:
    files: list[MediaAttachment] = []
    notes: list[str] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        found = _parse_file_attachment(entry)
        if found is not None:
            files.append(found)
        else:
            name = entry.get("name") or entry.get("filename") or entry.get("mime") or "file"
            notes.append(file_note(str(name), "its content is not in the session"))
    return tuple(files), notes


def _parse_file_attachment(entry: Mapping[str, object]) -> MediaAttachment | None:
    data = entry.get("data")
    mime = str(entry.get("mime") or "application/octet-stream")
    fname = str(entry["name"]) if isinstance(entry.get("name"), str) else None
    if isinstance(data, str) and data:
        return MediaAttachment(mime_type=mime, base64_data=data, filename=fname)
    uri = entry.get("uri") or entry.get("url")
    if isinstance(uri, str) and ";base64," in uri:
        header, b64 = uri.split(";base64,", 1)
        if header.startswith("data:") and len(header) > 5:
            mime = header[5:]
        return MediaAttachment(mime_type=mime, base64_data=b64, filename=fname)
    return None


def _extract_archive_path(summary_text: str) -> str | None:
    match = _ARCHIVE_LINE_RE.search(summary_text)
    return match.group(1).strip() if match else None


class _OpenCodeParser:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.events: list[TimelineEvent] = []
        self.origins: list[OriginStamp] = []
        self.consumed_subagents: set[str] = set()
        self.inferred_switch_ids: set[int] = set()
        self.turn_index = -1
        self.primary_model: str | None = None
        self.primary_provider: str | None = None
        self.current_model: str | None = None
        self.current_agent: str | None = None
        self.current_cwd: str | None = None

    def _absorb_embedded(self, text: str, turn_idx: int) -> str:
        orgs, embedded, cleaned = extract_embedded_rehitch_items(text)
        for stamp in orgs:
            if stamp not in self.origins:
                self.origins.append(stamp)
        for ev in embedded:
            self.events.append(ev.model_copy(update={"turn_index": turn_idx}))
            if isinstance(ev, SubagentRunEvent):
                self.consumed_subagents.add(ev.subagent_id)
        return cleaned

    def handle_v2_user(self, rec_idx: int, msg: Mapping[str, object]) -> None:
        ts = epoch_ms_to_iso(_as_map(msg.get("time")).get("created"))
        next_turn = max(0, self.turn_index + 1)
        cleaned = self._absorb_embedded(str(msg.get("text") or ""), next_turn)
        self.turn_index = next_turn
        attachments, notes = _split_files(_as_list(msg.get("files")))
        cleaned = "\n\n".join([*([cleaned] if cleaned else []), *notes])
        self.events.append(
            UserMessageEvent(
                text=cleaned,
                attachments=attachments,
                timestamp=ts,
                turn_index=next_turn,
                provenance=ProvenanceRef(
                    source_harness="opencode",
                    source_session_id=self.session_id,
                    record_index=rec_idx,
                    native_record_type="user",
                    native_id=str(msg.get("id") or ""),
                ),
            )
        )

    def _extract_tool_output(
        self,
        state: Mapping[str, object],
        status: str,
    ) -> tuple[str, tuple[MediaAttachment, ...], bool]:
        blocks = _as_list(state.get("content"))
        texts: list[str] = []
        files: list[MediaAttachment] = []
        for b in blocks:
            if not isinstance(b, Mapping):
                continue
            if b.get("type") == "text" and isinstance(b.get("text"), str):
                texts.append(b["text"])
            elif b.get("type") == "file":
                found, notes = _split_files([b])
                files.extend(found)
                texts.extend(notes)
        if status == "error":
            err = state.get("error")
            msg_text = str(err.get("message") if isinstance(err, Mapping) else err or "")
            return msg_text, tuple(files), True
        if not texts and isinstance(state.get("output"), str):
            texts.append(str(state["output"]))
        return "\n".join(texts), tuple(files), False

    def _handle_tool_part(
        self,
        rec_idx: int,
        block_idx: int,
        part: Mapping[str, object],
        ts: str | None,
    ) -> None:
        state = _as_map(part.get("state"))
        status = str(state.get("status") or "completed")
        raw_name = str(part.get("name") or "tool")
        call_id = str(part.get("id") or f"oc-call-{rec_idx}-{block_idx}")
        args_json = _canonical_args(state.get("input", {}))

        raw_out, attachments, is_err = self._extract_tool_output(state, status)
        src_harness, decoded_name, clean_out = decode_tool_name(raw_name, "opencode", raw_out)
        is_incomplete = status in _INCOMPLETE_STATUSES
        native_type = "incomplete_tool_call" if is_incomplete else "tool"
        t_map = _as_map(part.get("time"))
        self.events.append(
            ToolExchangeEvent(
                call_id=call_id,
                tool_name=decoded_name,
                source_harness=src_harness,
                arguments_json=args_json,
                output_text=clean_out,
                output_attachments=attachments,
                is_error=is_err or is_incomplete,
                timestamp=epoch_ms_to_iso(t_map.get("created")) or ts,
                completed_at=epoch_ms_to_iso(t_map.get("completed")),
                turn_index=max(0, self.turn_index),
                provenance=ProvenanceRef(
                    source_harness="opencode",
                    source_session_id=self.session_id,
                    record_index=rec_idx,
                    block_index=block_idx,
                    native_record_type=native_type,
                    native_id=call_id,
                ),
            )
        )

    def _record_assistant_model(self, rec_idx: int, msg: Mapping[str, object], ts: str | None) -> tuple[str | None, str | None]:
        model_id, provider_id = _model_ref(msg.get("model"))
        if model_id and model_id != "opencode-default":
            if self.primary_model is None:
                self.primary_model = model_id
            if self.current_model and self.current_model != model_id:
                sw = StateSwitchEvent(
                    switch_type="model",
                    previous_value=self.current_model,
                    new_value=model_id,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=ProvenanceRef(
                        source_harness="opencode",
                        source_session_id=self.session_id,
                        record_index=rec_idx,
                        native_record_type="assistant_model_change",
                    ),
                )
                self.events.append(sw)
                self.inferred_switch_ids.add(id(sw))
            self.current_model = model_id
        if provider_id and provider_id != "opencode" and self.primary_provider is None:
            self.primary_provider = provider_id
        return model_id, provider_id

    def _handle_assistant_block(
        self,
        rec_idx: int,
        b_idx: int,
        block: Mapping[str, object],
        model_id: str | None,
        provider_id: str | None,
        ts: str | None,
        msg_id: str,
    ) -> None:
        btype = block.get("type")
        if btype == "reasoning":
            self.events.append(
                ReasoningSummaryEvent(
                    summary_text=str(block.get("text") or ""),
                    opaque_signature_omitted=_has_opaque_state(block),
                    model=model_id,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=ProvenanceRef(
                        source_harness="opencode",
                        source_session_id=self.session_id,
                        record_index=rec_idx,
                        block_index=b_idx,
                        native_record_type="reasoning",
                    ),
                )
            )
        elif btype == "tool":
            self._handle_tool_part(rec_idx, b_idx, block, ts)
        elif btype == "text":
            raw_text = str(block.get("text") or "")
            orgs, embedded, cleaned = extract_embedded_rehitch_items(raw_text)
            for stamp in orgs:
                if stamp not in self.origins:
                    self.origins.append(stamp)
            for ev in embedded:
                self.events.append(ev.model_copy(update={"turn_index": max(0, self.turn_index)}))
                if isinstance(ev, SubagentRunEvent):
                    self.consumed_subagents.add(ev.subagent_id)
            if cleaned or (not orgs and not embedded):
                self.events.append(
                    AssistantMessageEvent(
                        text=cleaned,
                        model=None if model_id == "opencode-default" else model_id,
                        provider=provider_id,
                        timestamp=ts,
                        turn_index=max(0, self.turn_index),
                        provenance=ProvenanceRef(
                            source_harness="opencode",
                            source_session_id=self.session_id,
                            record_index=rec_idx,
                            block_index=b_idx,
                            native_record_type="assistant",
                            native_id=msg_id,
                        ),
                    )
                )

    def handle_v2_assistant(self, rec_idx: int, msg: Mapping[str, object]) -> None:
        ts = epoch_ms_to_iso(_as_map(msg.get("time")).get("created"))
        model_id, provider_id = self._record_assistant_model(rec_idx, msg, ts)
        if _has_opaque_state(msg):
            self.events.append(
                ReasoningSummaryEvent(
                    summary_text="",
                    opaque_signature_omitted=True,
                    model=model_id,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=ProvenanceRef(
                        source_harness="opencode",
                        source_session_id=self.session_id,
                        record_index=rec_idx,
                        native_record_type="provider_state_stripped",
                    ),
                )
            )

        msg_id = str(msg.get("id") or "")
        for b_idx, block in enumerate(_as_list(msg.get("content"))):
            if isinstance(block, Mapping):
                self._handle_assistant_block(rec_idx, b_idx, block, model_id, provider_id, ts, msg_id)

    def _handle_shell(self, rec_idx: int, msg: Mapping[str, object], ts: str | None) -> None:
        raw_out = msg.get("output")
        if isinstance(raw_out, str):
            out_text = raw_out
        else:
            out_text = str(_as_map(raw_out).get("output") or "")
        exit_code = msg.get("exit")
        is_err = msg.get("status") == "killed" or (isinstance(exit_code, int) and exit_code != 0)
        self.events.append(
            ToolExchangeEvent(
                call_id=str(msg.get("shellID") or f"sh_{rec_idx}"),
                tool_name="opencode_shell",
                source_harness="opencode",
                arguments_json=json.dumps({"command": str(msg.get("command") or "")}, ensure_ascii=False, separators=(",", ":")),
                output_text=out_text,
                is_error=is_err,
                timestamp=ts,
                turn_index=max(0, self.turn_index),
                provenance=ProvenanceRef(
                    source_harness="opencode",
                    source_session_id=self.session_id,
                    record_index=rec_idx,
                    native_record_type="shell",
                ),
            )
        )

    def _handle_shell_or_notice(self, rec_idx: int, mtype: str, msg: Mapping[str, object], ts: str | None) -> None:
        if mtype == "shell":
            self._handle_shell(rec_idx, msg, ts)
            return
        text = str(msg.get("text") or "")
        if not text.strip() or _SUBAGENT_REPORT_RE.match(text):
            # What a subagent reports travels with its run.
            return
        label = str((msg.get("name") if mtype == "skill" else msg.get("description")) or "")
        call_id = str(msg.get("id") or f"notice_{rec_idx}")
        self.events.append(
            ToolExchangeEvent(
                call_id=call_id,
                tool_name=f"opencode_{'skill' if mtype == 'skill' else 'notice'}",
                source_harness="opencode",
                arguments_json=json.dumps({"name": label}, ensure_ascii=False, separators=(",", ":")),
                output_text=text,
                timestamp=ts,
                turn_index=max(0, self.turn_index),
                provenance=ProvenanceRef(
                    source_harness="opencode",
                    source_session_id=self.session_id,
                    record_index=rec_idx,
                    native_record_type=mtype,
                    native_id=call_id,
                ),
            )
        )

    def handle_v2_control_or_shell(self, rec_idx: int, mtype: str, msg: Mapping[str, object]) -> None:
        ts = epoch_ms_to_iso(_as_map(msg.get("time")).get("created"))
        if mtype == "compaction":
            if msg.get("status") == "failed":
                return
            summary_text = str(msg.get("summary") or "")
            self.events.append(
                CompactionEvent(
                    summary_text=summary_text,
                    recent_context=str(msg.get("recent") or _as_map(msg.get("metadata")).get("recent") or ""),
                    archive_path=_extract_archive_path(summary_text),
                    auto=(msg.get("reason") != "manual"),
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=ProvenanceRef(
                        source_harness="opencode",
                        source_session_id=self.session_id,
                        record_index=rec_idx,
                        native_record_type="compaction",
                    ),
                )
            )
        elif mtype == "model-switched":
            new_m, _ = _model_ref(msg.get("model"))
            prev_m, _ = _model_ref(msg.get("previous"))
            if new_m:
                self.current_model = new_m
                self.events.append(
                    StateSwitchEvent(
                        switch_type="model",
                        previous_value=prev_m,
                        new_value=new_m,
                        timestamp=ts,
                        turn_index=max(0, self.turn_index),
                        provenance=ProvenanceRef(
                            source_harness="opencode",
                            source_session_id=self.session_id,
                            record_index=rec_idx,
                            native_record_type="model-switched",
                        ),
                    )
                )
        elif mtype == "agent-switched":
            agent = str(msg.get("agent") or "")
            if agent:
                self.current_agent = agent
                prev_raw = msg.get("previous")
                self.events.append(
                    StateSwitchEvent(
                        switch_type="agent_mode",
                        previous_value=str(prev_raw) if isinstance(prev_raw, str) else None,
                        new_value=agent,
                        timestamp=ts,
                        turn_index=max(0, self.turn_index),
                        provenance=ProvenanceRef(
                            source_harness="opencode",
                            source_session_id=self.session_id,
                            record_index=rec_idx,
                            native_record_type="agent-switched",
                        ),
                    )
                )
        elif mtype == "location-switched":
            new_cwd = _location_path(msg.get("location"))
            prev_obj = msg.get("previous")
            prev_cwd = _location_path(_as_map(prev_obj).get("location")) or _location_path(prev_obj)
            if new_cwd:
                self.current_cwd = new_cwd
                self.events.append(
                    StateSwitchEvent(
                        switch_type="cwd",
                        previous_value=prev_cwd,
                        new_value=new_cwd,
                        timestamp=ts,
                        turn_index=max(0, self.turn_index),
                        provenance=ProvenanceRef(
                            source_harness="opencode",
                            source_session_id=self.session_id,
                            record_index=rec_idx,
                            native_record_type="location-switched",
                        ),
                    )
                )
        else:
            self._handle_shell_or_notice(rec_idx, mtype, msg, ts)

    def _handle_legacy_part(
        self,
        rec_idx: int,
        b_idx: int,
        part: Mapping[str, object],
        model_id: str | None,
        provider_id: str | None,
        ts: str | None,
    ) -> None:
        ptype = part.get("type")
        if ptype == "reasoning":
            self.events.append(
                ReasoningSummaryEvent(
                    summary_text=str(part.get("text") or ""),
                    opaque_signature_omitted=_has_opaque_state(part),
                    model=model_id,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=ProvenanceRef(
                        source_harness="opencode",
                        source_session_id=self.session_id,
                        record_index=rec_idx,
                        block_index=b_idx,
                        native_record_type="legacy_reasoning",
                    ),
                )
            )
        elif ptype == "tool":
            st = _as_map(part.get("state"))
            status = str(st.get("status") or "completed")
            is_incomplete = status in _INCOMPLETE_STATUSES
            out_str = str(st.get("output") or st.get("error") or "")
            src_h, dec_tool, clean_out = decode_tool_name(
                str(part.get("tool") or "tool"), "opencode", out_str
            )
            self.events.append(
                ToolExchangeEvent(
                    call_id=str(part.get("callID") or f"oc-leg-{rec_idx}-{b_idx}"),
                    tool_name=dec_tool,
                    source_harness=src_h,
                    arguments_json=_canonical_args(st.get("input", {})),
                    output_text=clean_out,
                    is_error=(status == "error" or is_incomplete),
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=ProvenanceRef(
                        source_harness="opencode",
                        source_session_id=self.session_id,
                        record_index=rec_idx,
                        block_index=b_idx,
                        native_record_type="incomplete_tool_call" if is_incomplete else "legacy_tool",
                    ),
                )
            )
        elif ptype == "text":
            cleaned = self._absorb_embedded(str(part.get("text") or ""), max(0, self.turn_index))
            if cleaned:
                self.events.append(
                    AssistantMessageEvent(
                        text=cleaned,
                        model=model_id,
                        provider=provider_id,
                        timestamp=ts,
                        turn_index=max(0, self.turn_index),
                        provenance=ProvenanceRef(
                            source_harness="opencode",
                            source_session_id=self.session_id,
                            record_index=rec_idx,
                            block_index=b_idx,
                            native_record_type="legacy_assistant",
                        ),
                    )
                )

    def handle_legacy_message(self, rec_idx: int, msg: Mapping[str, object]) -> None:
        info = _as_map(msg.get("info"))
        parts = _as_list(msg.get("parts"))
        role = str(info.get("role") or "")
        ts = epoch_ms_to_iso(_as_map(info.get("time")).get("created"))
        if role == "user":
            texts = [str(p.get("text") or "") for p in parts if isinstance(p, Mapping) and p.get("type") == "text"]
            attachments, notes = _split_files(
                [p for p in parts if isinstance(p, Mapping) and p.get("type") == "file"]
            )
            texts.extend(notes)
            next_turn = max(0, self.turn_index + 1)
            cleaned = self._absorb_embedded("\n".join(texts), next_turn)
            self.turn_index = next_turn
            self.events.append(
                UserMessageEvent(
                    text=cleaned,
                    attachments=attachments,
                    timestamp=ts,
                    turn_index=next_turn,
                    provenance=ProvenanceRef(
                        source_harness="opencode",
                        source_session_id=self.session_id,
                        record_index=rec_idx,
                        native_record_type="legacy_user",
                    ),
                )
            )
            return

        model_id = str(info.get("modelID") or "") or None
        provider_id = str(info.get("providerID") or "") or None
        if model_id:
            if self.primary_model is None:
                self.primary_model = model_id
            if self.current_model and self.current_model != model_id:
                sw = StateSwitchEvent(
                    switch_type="model",
                    previous_value=self.current_model,
                    new_value=model_id,
                    timestamp=ts,
                    turn_index=max(0, self.turn_index),
                    provenance=ProvenanceRef(
                        source_harness="opencode",
                        source_session_id=self.session_id,
                        record_index=rec_idx,
                        native_record_type="legacy_model_change",
                    ),
                )
                self.events.append(sw)
                self.inferred_switch_ids.add(id(sw))
            self.current_model = model_id
        if provider_id and self.primary_provider is None:
            self.primary_provider = provider_id
        for b_idx, part in enumerate(parts):
            if isinstance(part, Mapping):
                self._handle_legacy_part(rec_idx, b_idx, part, model_id, provider_id, ts)


def _child_agent_name(child_bundle: Mapping[str, object]) -> str | None:
    messages = _as_list(child_bundle.get("messages"))
    for msg in messages:
        if isinstance(msg, Mapping):
            agent = msg.get("agent")
            if isinstance(agent, str) and agent.strip():
                return agent.strip()
    return None


def _marked_child_status(
    child_bundle: Mapping[str, object],
) -> Literal["completed", "failed", "interrupted"] | None:
    outcome = _OUTCOMES.get(str(_as_map(child_bundle.get("info")).get("outcome")))
    if outcome is not None:
        return outcome
    infos = [_as_map(_as_map(msg).get("info")) or _as_map(msg) for msg in _as_list(child_bundle.get("messages"))]
    answers = [info for info in infos if "assistant" in (info.get("role"), info.get("type"))]
    if not answers:
        return None
    error = answers[-1].get("error")
    if error:
        kind = str(_as_map(error).get("name") or _as_map(error).get("type"))
        return "interrupted" if "abort" in kind.lower() else "failed"
    time = _as_map(answers[-1].get("time"))
    return "interrupted" if time.get("created") and not time.get("completed") else None


def _child_to_subagent_run(
    parent_session_id: str,
    child_id: str,
    child_bundle: Mapping[str, object],
    rec_index: int,
    turn_index: int,
) -> SubagentRunEvent:
    child_session = parse_opencode_bundle(
        bundle=child_bundle,
        source_path=f"opencode-child:{child_id}",
        source_sha256="0" * 64,
        children=(),
    )
    prompt = next(
        (ev.text for ev in child_session.events if isinstance(ev, UserMessageEvent)),
        child_session.title or child_id,
    )
    final_output = next(
        (ev.text for ev in reversed(child_session.events) if isinstance(ev, AssistantMessageEvent)),
        "",
    )
    steps = tuple(
        SubagentStepSummary(
            tool_name=ev.tool_name,
            arguments_preview=ev.arguments_json[:160],
            output_preview=ev.output_text[:160],
            is_error=ev.is_error,
        )
        for ev in child_session.events
        if isinstance(ev, ToolExchangeEvent)
    )
    only_errors = any(step.is_error for step in steps) and not final_output
    role = child_session.title or _child_agent_name(child_bundle) or "opencode-subagent"
    return SubagentRunEvent(
        subagent_id=child_id,
        role_or_name=role,
        model=child_session.primary_model,
        prompt=prompt,
        status=_marked_child_status(child_bundle) or ("failed" if only_errors else "completed"),
        tool_steps=steps,
        final_output=final_output,
        timestamp=child_session.started_at,
        completed_at=child_session.updated_at,
        turn_index=turn_index,
        provenance=ProvenanceRef(
            source_harness="opencode",
            source_session_id=parent_session_id,
            record_index=rec_index,
            native_record_type="opencode_child_session",
            native_id=child_id,
        ),
    )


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


def parse_opencode_bundle(
    bundle: Mapping[str, object],
    source_path: str,
    source_sha256: str,
    children: Sequence[tuple[str, Mapping[str, object]]] = (),
) -> CanonicalSession:

    """

    Parse an OpenCode 2.x `SessionTransfer.Data` dictionary or legacy 1.x export into a `CanonicalSession`.


    Parameters
    ----------
    bundle : Mapping[str, object]
        Parsed OpenCode JSON dictionary containing `info` and `messages`.
    source_path : str
        Originating file path or `opencode.db#<session_id>` locator.
    source_sha256 : str
        SHA-256 hex digest of the originating JSON or DB payload.
    children : Sequence[tuple[str, Mapping[str, object]]]
        Bundles of descendant sessions. Those whose `parentID` names another session than this one are passed over.


    Returns
    -------
    CanonicalSession
        Ordered canonical session ready for normalization and cross-harness emission.


    Raises
    ------
    CorruptSessionError
        When the bundle lacks required `info` or `messages` structures.

    """

    info = bundle.get("info")
    messages = bundle.get("messages")
    if not isinstance(info, Mapping) or not isinstance(messages, list):
        raise CorruptSessionError(f"OpenCode payload missing info/messages: {source_path}")

    session_id = str(info.get("id") or Path(source_path).stem)
    cwd = _location_path(info.get("location")) or (
        str(info["directory"]) if isinstance(info.get("directory"), str) else None
    )
    title_raw = info.get("title")
    title = str(title_raw).strip() if isinstance(title_raw, str) and title_raw.strip() else None
    t_info = _as_map(info.get("time"))
    started_at = epoch_ms_to_iso(t_info.get("created"))
    updated_at = epoch_ms_to_iso(t_info.get("updated")) or started_at

    parser = _OpenCodeParser(session_id=session_id)
    parser.current_cwd = cwd
    for idx, msg in enumerate(messages):
        if not isinstance(msg, Mapping):
            continue
        if "info" in msg and "parts" in msg:
            parser.handle_legacy_message(idx, msg)
        else:
            mtype = str(msg.get("type") or "")
            if mtype == "user":
                parser.handle_v2_user(idx, msg)
            elif mtype == "assistant":
                parser.handle_v2_assistant(idx, msg)
            elif mtype in _CONTROL_TYPES:
                parser.handle_v2_control_or_shell(idx, mtype, msg)

    for c_idx, (cid, child_bundle) in enumerate(children):
        is_direct = _as_map(child_bundle.get("info")).get("parentID", session_id) == session_id
        if is_direct and cid not in parser.consumed_subagents:
            parser.events.append(
                _child_to_subagent_run(
                    parent_session_id=session_id,
                    child_id=cid,
                    child_bundle=child_bundle,
                    rec_index=len(messages) + c_idx,
                    turn_index=max(0, parser.turn_index),
                )
            )

    filtered_events = tuple(_dedup_inferred_switches(parser.events, parser.inferred_switch_ids))
    return CanonicalSession(
        session_id=session_id,
        source_harness="opencode",
        source_path=source_path,
        source_sha256=source_sha256,
        cwd=cwd,
        title=title,
        started_at=started_at,
        updated_at=updated_at,
        origin_chain=tuple(parser.origins),
        primary_model=parser.primary_model,
        primary_provider=parser.primary_provider,
        events=filtered_events,
        raw_record_count=len(messages),
    )


def child_bundle_path(primary_path: Path, number: int) -> Path:

    """

    Name the file that holds a descendant session beside the bundle file of its ancestor.


    Parameters
    ----------
    primary_path : Path
        Bundle file of the session the descendants belong to.
    number : int
        Position of the descendant, counted from one.


    Returns
    -------
    path : Path
        Sibling path ending in `.child-<number>.opencode.json`.


    Raises
    ------
    None.

    """

    base = primary_path.name.removesuffix(".json").removesuffix(".opencode")
    return primary_path.with_name(f"{base}.child-{number}.opencode.json")


def _load_bundle_json(path: Path, max_source_bytes: int) -> tuple[Mapping[str, object], str, int]:
    raw, sha_hex = read_bounded_bytes(path, max_source_bytes=max_source_bytes)
    try:
        loaded = load_json(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CorruptSessionError(f"Invalid OpenCode bundle JSON in {path}: {exc}") from exc
    if not isinstance(loaded, Mapping):
        raise CorruptSessionError(f"OpenCode bundle root must be a JSON object: {path}")
    return loaded, sha_hex, len(raw)


def load_bundle_files(
    path: Path,
    max_source_bytes: int,
) -> tuple[Mapping[str, object], str, list[tuple[str, Mapping[str, object]]]]:

    """

    Load an OpenCode bundle file together with the descendant sessions stored beside it.


    Parameters
    ----------
    path : Path
        Bundle file of the session itself.
    max_source_bytes : int
        Maximum permitted size of all files together.


    Returns
    -------
    loaded : tuple[Mapping[str, object], str, list[tuple[str, Mapping[str, object]]]]
        Bundle, its SHA-256 digest, and `(session_id, bundle)` tuples of the descendants.


    Raises
    ------
    None.

    """

    bundle, sha_hex, used_bytes = _load_bundle_json(path, max_source_bytes)
    children: list[tuple[str, Mapping[str, object]]] = []
    while (child_path := child_bundle_path(path, len(children) + 1)).is_file():
        child, _, size = _load_bundle_json(child_path, max_source_bytes - used_bytes)
        used_bytes += size
        children.append((str(_as_map(child.get("info")).get("id")), child))
    return bundle, sha_hex, children


def read_opencode_bundle_file(path: Path, max_source_bytes: int) -> CanonicalSession:

    """

    Read and parse an OpenCode standalone `.json` session bundle from disk cleanly.


    Parameters
    ----------
    path : Path
        Filesystem path to the OpenCode bundle JSON file.
    max_source_bytes : int
        Maximum permitted file byte limit.


    Returns
    -------
    CanonicalSession
        Parsed canonical session derived from the JSON bundle.


    Raises
    ------
    None.

    """

    bundle, sha_hex, children = load_bundle_files(path, max_source_bytes)
    return parse_opencode_bundle(
        bundle=bundle,
        source_path=str(path),
        source_sha256=sha_hex,
        children=children,
    )
