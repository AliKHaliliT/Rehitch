import json
import re
from collections.abc import Mapping
from pathlib import Path

from rehitch.adapters.filesystem import read_bounded_jsonl
from rehitch.core.json_text import load_json
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.events import SubagentRunEvent, SubagentStepSummary
from rehitch.domain.schemas.provenance import ProvenanceRef

_UUID_SUFFIX_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$")


def _extract_stem_uuid(stem: str) -> str:
    match = _UUID_SUFFIX_RE.search(stem)
    return match.group(1).lower() if match is not None else stem


def _extract_subagent_link(meta_payload: Mapping[str, object]) -> tuple[bool, str | None, str | None]:
    is_sub = meta_payload.get("thread_source") == "subagent"
    parent_id = meta_payload.get("parent_session_id") or meta_payload.get("parent_thread_id")
    role_name: str | None = None
    raw_source = meta_payload.get("source")
    if isinstance(raw_source, Mapping) and "subagent" in raw_source:
        is_sub = True
        sub_obj = raw_source.get("subagent")
        if isinstance(sub_obj, Mapping):
            spawn = sub_obj.get("thread_spawn")
            if isinstance(spawn, Mapping):
                parent_id = parent_id or spawn.get("parent_thread_id") or spawn.get("parent_session_id")
                nick = spawn.get("agent_nickname")
                role = spawn.get("agent_role")
                if isinstance(nick, str) and nick.strip():
                    role_name = nick.strip()
                elif isinstance(role, str) and role.strip():
                    role_name = role.strip()
    parent_str = parent_id.strip() if isinstance(parent_id, str) and parent_id.strip() else None
    return is_sub, parent_str, role_name


def _peek_matches_parent(candidate: Path, parent_session_id: str) -> bool:
    try:
        if candidate.is_symlink():
            return False
        with candidate.open("rb") as handle:
            head = handle.read(65_536).decode("utf-8", errors="replace")
    except OSError:
        return False
    for raw_line in head.split("\n"):
        line = raw_line.rstrip("\r").strip().lstrip("\ufeff")
        if not line:
            continue
        try:
            rec = load_json(line)
        except json.JSONDecodeError:
            return False
        if not isinstance(rec, Mapping) or rec.get("type") != "session_meta":
            return False
        payload = rec.get("payload")
        if not isinstance(payload, Mapping):
            return False
        is_sub, linked_parent, _ = _extract_subagent_link(payload)
        return is_sub and linked_parent == parent_session_id
    return False


def _extract_msg_text(content: object) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            item["text"]
            for item in content
            if isinstance(item, Mapping)
            and item.get("type") in {"input_text", "output_text", "text", "Text"}
            and isinstance(item.get("text"), str)
        ]
        return "\n".join(parts).strip()
    return ""


def _step_codex_subagent_record(
    rec: Mapping[str, object],
    state: dict[str, str | None],
    pending_calls: dict[str, tuple[str, str]],
    steps: list[SubagentStepSummary],
) -> None:
    ts = rec.get("timestamp")
    if isinstance(ts, str):
        state["started_at"] = state["started_at"] or ts
        state["completed_at"] = ts
    rtype = rec.get("type")
    payload = rec.get("payload")
    if not isinstance(payload, Mapping):
        return
    if rtype == "turn_context" and isinstance(payload.get("model"), str):
        state["model"] = str(payload["model"])
    elif rtype == "event_msg":
        _step_subagent_event_msg(payload, state)
    elif rtype == "response_item":
        _collect_subagent_response_item(payload, state, pending_calls, steps)


def _step_subagent_event_msg(payload: Mapping[str, object], state: dict[str, str | None]) -> None:
    ptype = payload.get("type")
    msg = str(payload.get("message") or "").strip()
    if ptype == "user_message" and not state["prompt"] and msg:
        state["prompt"] = msg
    elif ptype == "agent_message" and msg:
        state["final_output"] = msg
    elif ptype == "item_completed":
        item = payload.get("item")
        if isinstance(item, Mapping):
            text = _extract_msg_text(item.get("content")) or str(item.get("text") or "").strip()
            if item.get("type") == "UserMessage" and not state["prompt"] and text:
                state["prompt"] = text
            elif item.get("type") == "AgentMessage" and text:
                state["final_output"] = text


def _collect_subagent_response_item(
    payload: Mapping[str, object],
    state: dict[str, str | None],
    pending_calls: dict[str, tuple[str, str]],
    steps: list[SubagentStepSummary],
) -> None:
    ptype = payload.get("type")
    if ptype == "message":
        text = _extract_msg_text(payload.get("content"))
        role = payload.get("role")
        if role == "user" and not state["prompt"] and text:
            state["prompt"] = text
        elif role == "assistant" and text:
            state["final_output"] = text
    elif ptype in {"function_call", "custom_tool_call"}:
        cid = str(payload.get("call_id") or "")
        name = str(payload.get("name") or "tool")
        raw_args = payload.get("arguments") if "arguments" in payload else payload.get("input", "{}")
        args = raw_args if isinstance(raw_args, str) else json.dumps(raw_args, ensure_ascii=False)
        if cid:
            pending_calls[cid] = (name, args[:160])
    elif ptype in {"function_call_output", "custom_tool_call_output"}:
        cid = str(payload.get("call_id") or "")
        name, args = pending_calls.pop(cid, ("tool", "{}"))
        raw_out = payload.get("output") or ""
        out = raw_out if isinstance(raw_out, str) else json.dumps(raw_out, ensure_ascii=False)
        steps.append(
            SubagentStepSummary(
                tool_name=name,
                arguments_preview=args,
                output_preview=out[:160],
                is_error=bool(payload.get("is_error", False)),
            )
        )


def _extract_codex_subagent_body(
    records: list[dict[str, object]],
    parent_session_id: str,
    file_path: Path,
) -> SubagentRunEvent | None:
    if not records or records[0].get("type") != "session_meta":
        return None
    meta_payload = records[0].get("payload")
    if not isinstance(meta_payload, Mapping):
        return None
    is_sub, linked_parent, role_name = _extract_subagent_link(meta_payload)
    if not is_sub or linked_parent != parent_session_id:
        return None

    sub_id = str(meta_payload.get("session_id") or meta_payload.get("id") or _extract_stem_uuid(file_path.stem))
    state: dict[str, str | None] = {
        "prompt": None,
        "final_output": None,
        "model": None,
        "started_at": None,
        "completed_at": None,
    }
    steps: list[SubagentStepSummary] = []
    pending_calls: dict[str, tuple[str, str]] = {}

    for rec in records:
        _step_codex_subagent_record(rec, state, pending_calls, steps)

    final_output = state["final_output"] or "(no assistant output recorded)"
    return SubagentRunEvent(
        subagent_id=sub_id,
        role_or_name=role_name or f"codex-subagent:{sub_id[:8]}",
        model=state["model"],
        prompt=state["prompt"] or "(delegated subagent task)",
        status="completed" if state["final_output"] else "interrupted",
        tool_steps=tuple(steps),
        final_output=final_output,
        timestamp=state["started_at"],
        completed_at=state["completed_at"],
        turn_index=0,
        provenance=ProvenanceRef(
            source_harness="codex",
            source_session_id=parent_session_id,
            record_index=0,
            native_record_type="subagent_rollout",
            native_id=sub_id,
        ),
    )


def read_codex_subagents(
    rollout_path: Path,
    parent_session_id: str,
    max_source_bytes: int = 67_108_864,
    max_record_bytes: int = 16_777_216,
    max_records: int = 50_000,
) -> list[SubagentRunEvent]:

    """

    Discover sibling Codex subagent rollout files linked to `parent_session_id`.


    Parameters
    ----------
    rollout_path : Path
        Filesystem path to the parent Codex rollout JSONL file.
    parent_session_id : str
        Parent Codex session identifier.
    max_source_bytes : int
        Maximum bytes permitted per sibling rollout file.
    max_record_bytes : int
        Maximum UTF-8 line byte size inside a subagent rollout.
    max_records : int
        Maximum JSONL records read from a subagent rollout.


    Returns
    -------
    subagents : list[SubagentRunEvent]
        Normalized subagent run summaries discovered in the sibling date folder.


    Raises
    ------
    None.

    """

    parent_dir = rollout_path.parent
    if not parent_dir.is_dir():
        return []
    found: list[SubagentRunEvent] = []
    for candidate in sorted(parent_dir.glob("rollout-*.jsonl")):
        if candidate == rollout_path or not _peek_matches_parent(candidate, parent_session_id):
            continue
        try:
            records, _ = read_bounded_jsonl(
                candidate,
                max_source_bytes=max_source_bytes,
                max_record_bytes=max_record_bytes,
                max_records=max_records,
            )
        except (OSError, CorruptSessionError):
            continue
        parsed = _extract_codex_subagent_body(records, parent_session_id, candidate)
        if parsed is not None:
            found.append(parsed)
    return found
