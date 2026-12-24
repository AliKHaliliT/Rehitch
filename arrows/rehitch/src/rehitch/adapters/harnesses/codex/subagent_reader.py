import json
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from rehitch.adapters.filesystem import read_bounded_jsonl
from rehitch.core.json_text import load_json
from rehitch.core.logging import get_package_logger
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.events import SubagentRunEvent, SubagentStepSummary
from rehitch.domain.schemas.provenance import ProvenanceRef

_UUID_SUFFIX_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$")
_EVENT_ROLES = {"user_message": "user", "agent_message": "assistant"}
_ITEM_ROLES = {"UserMessage": "user", "AgentMessage": "assistant"}

logger = get_package_logger("adapters.harnesses")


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


def _read_message(rec: Mapping[str, object]) -> tuple[str, str]:
    payload = rec.get("payload")
    if not isinstance(payload, Mapping):
        return "", ""
    rtype, ptype = rec.get("type"), str(payload.get("type"))
    if rtype == "response_item" and ptype == "message":
        return str(payload.get("role")), _extract_msg_text(payload.get("content"))
    if rtype == "event_msg" and ptype in _EVENT_ROLES:
        return _EVENT_ROLES[ptype], str(payload.get("message") or "").strip()
    item = payload.get("item")
    if rtype == "event_msg" and ptype == "item_completed" and isinstance(item, Mapping):
        text = _extract_msg_text(item.get("content")) or str(item.get("text") or "").strip()
        return _ITEM_ROLES.get(str(item.get("type")), ""), text
    return "", ""


def _is_run_step(rec: Mapping[str, object], ptype: str) -> bool:
    is_step = ptype == "reasoning" or ptype.endswith(("_call", "_call_output"))
    return rec.get("type") == "response_item" and is_step


def _decide_status(records: list[dict[str, object]]) -> Literal["completed", "failed", "interrupted"]:
    open_calls: set[str] = set()
    ending: Literal["completed", "failed", "interrupted"] = "interrupted"
    # A `task_complete` only confirms what the items before it show, and older rollouts have none.
    for rec in records:
        payload = rec.get("payload")
        if not isinstance(payload, Mapping):
            continue
        ptype = str(payload.get("type"))
        call_id = str(payload.get("call_id") or "")
        role, text = _read_message(rec)
        if role == "user":
            open_calls.clear()
            ending = "interrupted"
        elif role == "assistant" and text:
            ending = "completed"
        elif rec.get("type") == "event_msg" and ptype in ("turn_aborted", "error"):
            ending = "failed" if ptype == "error" else "interrupted"
        elif _is_run_step(rec, ptype):
            ending = "interrupted"
            if ptype in ("function_call", "custom_tool_call"):
                open_calls.add(call_id)
            elif ptype.endswith("_output"):
                open_calls.discard(call_id)
    return "interrupted" if ending == "completed" and open_calls else ending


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
    elif rtype == "response_item":
        _collect_subagent_tool_item(payload, pending_calls, steps)
    role, text = _read_message(rec)
    if role == "user":
        state["prompt"] = state["prompt"] or text
    elif role == "assistant":
        state["final_output"] = text or state["final_output"]


def _collect_subagent_tool_item(
    payload: Mapping[str, object],
    pending_calls: dict[str, tuple[str, str]],
    steps: list[SubagentStepSummary],
) -> None:
    ptype = payload.get("type")
    if ptype in {"function_call", "custom_tool_call"}:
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
        status=_decide_status(records),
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
        except (OSError, CorruptSessionError) as exc:
            logger.warning("Left out unreadable subagent rollout %s: %s", candidate, exc)
            continue
        parsed = _extract_codex_subagent_body(records, parent_session_id, candidate)
        if parsed is None:
            continue
        if any(run.subagent_id == parsed.subagent_id for run in found):
            logger.warning("Left out subagent rollout %s: an earlier rollout has the same id", candidate)
            continue
        found.append(parsed)
    return found
