import json
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from rehitch.adapters.filesystem import is_safe_file_name, read_bounded_jsonl
from rehitch.adapters.harnesses.claude.graph_walker import extract_active_records
from rehitch.core.logging import get_package_logger
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.events import SubagentRunEvent, SubagentStepSummary
from rehitch.domain.schemas.provenance import ProvenanceRef

# Some records carry no stop reason or a null one, which tells nothing about how they ended.
_TURN_ENDING_REASONS = (None, "end_turn", "stop_sequence")
_INTERRUPT_MARKER = "[Request interrupted by user"

logger = get_package_logger("adapters.harnesses")


def _extract_text_blocks(content: object) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            item["text"]
            for item in content
            if isinstance(item, Mapping) and item.get("type") == "text" and isinstance(item.get("text"), str)
        ]
        return "\n".join(parts).strip()
    return ""


def _format_subagent_args(raw_input: object) -> str:
    if isinstance(raw_input, Mapping):
        return json.dumps(dict(raw_input), ensure_ascii=False, separators=(",", ":"), sort_keys=True)[:160]
    return str(raw_input)[:160]


def _step_subagent_record(
    rec: Mapping[str, object],
    state: dict[str, object],
    pending: dict[str, tuple[str, str]],
    steps: list[SubagentStepSummary],
) -> None:
    if isinstance(rec.get("agentId"), str):
        state["agent_id"] = str(rec["agentId"])
    if bool(rec.get("isMeta")) or bool(rec.get("isApiErrorMessage")):
        return
    msg = rec.get("message")
    if not isinstance(msg, Mapping):
        return
    raw_model = msg.get("model")
    if isinstance(raw_model, str) and raw_model.strip() and not raw_model.strip().startswith("<"):
        state["model"] = raw_model.strip()
    content = msg.get("content")
    if rec.get("type") == "user":
        _collect_subagent_tool_results(content, pending, steps)
        if not state["prompt"]:
            state["prompt"] = _extract_text_blocks(content)
    elif rec.get("type") == "assistant":
        text = _extract_text_blocks(content)
        if text:
            state["final_output"] = text
        _collect_subagent_tool_uses(content, pending)


def _message_content(rec: Mapping[str, object]) -> object:
    msg = rec.get("message")
    return msg.get("content") if isinstance(msg, Mapping) else None


def _block_ids(content: object, block_type: str, id_key: str) -> set[str]:
    blocks = content if isinstance(content, list) else []
    return {
        str(block.get(id_key) or "")
        for block in blocks
        if isinstance(block, Mapping) and block.get("type") == block_type
    }


def _has_open_call(conversation: list[Mapping[str, object]]) -> bool:
    open_calls: set[str] = set()
    for rec in conversation:
        content = _message_content(rec)
        # A new prompt starts a turn, and only the last turn decides whether the run was cut off.
        if rec.get("type") == "user" and _extract_text_blocks(content):
            open_calls.clear()
        open_calls |= _block_ids(content, "tool_use", "id")
        open_calls -= _block_ids(content, "tool_result", "tool_use_id")
    return bool(open_calls)


def _is_final_answer(rec: Mapping[str, object]) -> bool:
    msg = rec.get("message")
    if rec.get("type") != "assistant" or not isinstance(msg, Mapping):
        return False
    text = _extract_text_blocks(msg.get("content"))
    # Claude Code signs text of its own with a placeholder model such as <synthetic>.
    by_harness = str(msg.get("model")).startswith("<") or text.startswith(_INTERRUPT_MARKER)
    return bool(text) and not by_harness and msg.get("stop_reason") in _TURN_ENDING_REASONS


def _decide_status(records: list[Mapping[str, object]]) -> Literal["completed", "failed", "interrupted"]:
    conversation = [
        rec for rec in records if rec.get("type") in ("user", "assistant") and not bool(rec.get("isMeta"))
    ]
    if not conversation:
        return "interrupted"
    if bool(conversation[-1].get("isApiErrorMessage")):
        return "failed"
    settled = _is_final_answer(conversation[-1]) and not _has_open_call(conversation)
    return "completed" if settled else "interrupted"


def _parse_single_subagent_file(
    path: Path,
    parent_session_id: str,
    max_source_bytes: int,
    max_record_bytes: int,
    max_records: int,
) -> SubagentRunEvent | None:
    try:
        raw_records, _ = read_bounded_jsonl(
            path,
            max_source_bytes=max_source_bytes,
            max_record_bytes=max_record_bytes,
            max_records=max_records,
        )
        records = extract_active_records(raw_records)
    except CorruptSessionError as exc:
        logger.warning("Left out unreadable subagent transcript %s: %s", path, exc)
        return None
    if not records:
        return None

    state: dict[str, object] = {
        "agent_id": path.stem.removeprefix("agent-"),
        "prompt": "",
        "model": None,
        "final_output": "",
    }
    steps: list[SubagentStepSummary] = []
    pending: dict[str, tuple[str, str]] = {}
    started_at: str | None = None
    completed_at: str | None = None

    for rec in records:
        ts = rec.get("timestamp")
        if isinstance(ts, str):
            started_at = started_at or ts
            completed_at = ts
        _step_subagent_record(rec, state, pending, steps)

    agent_id = str(state["agent_id"])
    prompt = str(state["prompt"])
    model = state["model"] if isinstance(state["model"], str) else None
    final_output = str(state["final_output"])

    return SubagentRunEvent(
        subagent_id=agent_id,
        role_or_name=f"claude-subagent:{agent_id[:8]}",
        model=model,
        prompt=prompt or "(delegated subagent task)",
        status=_decide_status(records),
        tool_steps=tuple(steps),
        final_output=final_output or "(no assistant output recorded)",
        timestamp=started_at,
        completed_at=completed_at,
        turn_index=0,
        provenance=ProvenanceRef(
            source_harness="claude",
            source_session_id=parent_session_id,
            record_index=0,
            native_record_type="subagent_jsonl",
            native_id=agent_id,
        ),
    )


def _collect_subagent_tool_uses(content: object, pending: dict[str, tuple[str, str]]) -> None:
    if not isinstance(content, list):
        return
    for block in content:
        if isinstance(block, Mapping) and block.get("type") == "tool_use":
            cid = str(block.get("id") or "")
            name = str(block.get("name") or "tool")
            args = _format_subagent_args(block.get("input", {}))
            if cid:
                pending[cid] = (name, args)


def _collect_subagent_tool_results(
    content: object,
    pending: dict[str, tuple[str, str]],
    steps: list[SubagentStepSummary],
) -> None:
    if not isinstance(content, list):
        return
    for block in content:
        if isinstance(block, Mapping) and block.get("type") == "tool_result":
            cid = str(block.get("tool_use_id") or "")
            name, args = pending.pop(cid, ("tool", "{}"))
            raw_out = block.get("content", "")
            out_text = _extract_text_blocks(raw_out) if isinstance(raw_out, list) else str(raw_out)
            steps.append(
                SubagentStepSummary(
                    tool_name=name,
                    arguments_preview=args,
                    output_preview=out_text[:160],
                    is_error=bool(block.get("is_error", False)),
                )
            )


def read_claude_subagents(
    session_path: Path,
    session_id: str,
    max_source_bytes: int = 67_108_864,
    max_record_bytes: int = 16_777_216,
    max_records: int = 50_000,
) -> dict[str, SubagentRunEvent]:

    """

    Discover and summarize subagent JSONL transcripts nested under `<session_dir>/subagents/`.


    Parameters
    ----------
    session_path : Path
        Path to the parent Claude JSONL transcript file.
    session_id : str
        Canonical parent Claude session identifier; one that is no plain file name has no subagent folder.
    max_source_bytes : int
        Maximum bytes allowed per subagent JSONL file.
    max_record_bytes : int
        Maximum bytes allowed per line inside a subagent file.
    max_records : int
        Maximum records read from any one subagent file.


    Returns
    -------
    subagents : dict[str, SubagentRunEvent]
        Subagent run summaries indexed by `subagent_id`.


    Raises
    ------
    None.

    """

    if not is_safe_file_name(session_id):
        return {}
    subagents_dir = session_path.parent / session_id / "subagents"
    if not subagents_dir.is_dir():
        return {}
    found: dict[str, SubagentRunEvent] = {}
    for file in sorted(subagents_dir.glob("agent-*.jsonl")):
        parsed = _parse_single_subagent_file(
            file,
            parent_session_id=session_id,
            max_source_bytes=max_source_bytes,
            max_record_bytes=max_record_bytes,
            max_records=max_records,
        )
        if parsed is not None:
            found[parsed.subagent_id] = parsed
    return found
