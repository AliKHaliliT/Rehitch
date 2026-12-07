from collections.abc import Mapping
from pathlib import Path

from rehitch.adapters.filesystem import read_bounded_jsonl
from rehitch.domain.schemas.events import SubagentRunEvent, SubagentStepSummary
from rehitch.domain.schemas.provenance import ProvenanceRef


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
        ptype = payload.get("type")
        msg = str(payload.get("message") or "")
        if ptype == "user_message" and not state["prompt"] and msg:
            state["prompt"] = msg
        elif ptype == "agent_message" and msg:
            state["final_output"] = msg
    elif rtype == "response_item":
        _collect_subagent_response_item(payload, pending_calls, steps)


def _extract_codex_subagent_body(
    records: list[dict[str, object]],
    parent_session_id: str,
    file_path: Path,
) -> SubagentRunEvent | None:
    if not records or records[0].get("type") != "session_meta":
        return None
    meta_payload = records[0].get("payload")
    if not isinstance(meta_payload, Mapping) or meta_payload.get("thread_source") != "subagent":
        return None
    linked_parent = meta_payload.get("parent_session_id") or meta_payload.get("parent_thread_id")
    if isinstance(linked_parent, str) and linked_parent != parent_session_id:
        return None

    sub_id = str(meta_payload.get("session_id") or meta_payload.get("id") or file_path.stem)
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
        role_or_name=f"codex-subagent:{sub_id[:8]}",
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


def _collect_subagent_response_item(
    payload: Mapping[str, object],
    pending_calls: dict[str, tuple[str, str]],
    steps: list[SubagentStepSummary],
) -> None:
    ptype = payload.get("type")
    if ptype == "function_call":
        cid = str(payload.get("call_id") or "")
        name = str(payload.get("name") or "tool")
        args = str(payload.get("arguments") or "{}")[:160]
        if cid:
            pending_calls[cid] = (name, args)
    elif ptype == "function_call_output":
        cid = str(payload.get("call_id") or "")
        name, args = pending_calls.pop(cid, ("tool", "{}"))
        out = str(payload.get("output") or "")[:160]
        steps.append(SubagentStepSummary(tool_name=name, arguments_preview=args, output_preview=out))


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
        if candidate == rollout_path:
            continue
        records, _ = read_bounded_jsonl(
            candidate,
            max_source_bytes=max_source_bytes,
            max_record_bytes=max_record_bytes,
            max_records=max_records,
        )
        parsed = _extract_codex_subagent_body(records, parent_session_id, candidate)
        if parsed is not None:
            found.append(parsed)
    return found
