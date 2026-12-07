from collections.abc import Mapping
from pathlib import Path

from rehitch.adapters.filesystem import read_bounded_jsonl
from rehitch.domain.schemas.events import SubagentRunEvent, SubagentStepSummary
from rehitch.domain.schemas.provenance import ProvenanceRef


def _extract_text_blocks(content: object) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            item["text"]
            for item in content
            if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)
        ]
        return "\n".join(parts).strip()
    return ""


def _step_subagent_record(
    rec: Mapping[str, object],
    state: dict[str, object],
    pending: dict[str, tuple[str, str]],
    steps: list[SubagentStepSummary],
) -> None:
    if isinstance(rec.get("agentId"), str):
        state["agent_id"] = str(rec["agentId"])
    msg = rec.get("message")
    if not isinstance(msg, Mapping):
        return
    if isinstance(msg.get("model"), str):
        state["model"] = str(msg["model"])
    content = msg.get("content")
    if rec.get("type") == "user":
        if not state["prompt"]:
            state["prompt"] = _extract_text_blocks(content)
        _collect_subagent_tool_results(content, pending, steps)
    elif rec.get("type") == "assistant":
        text = _extract_text_blocks(content)
        if text:
            state["final_output"] = text
        _collect_subagent_tool_uses(content, pending)


def _parse_single_subagent_file(
    path: Path,
    parent_session_id: str,
    max_source_bytes: int,
    max_record_bytes: int,
    max_records: int,
) -> SubagentRunEvent | None:
    records, _ = read_bounded_jsonl(
        path,
        max_source_bytes=max_source_bytes,
        max_record_bytes=max_record_bytes,
        max_records=max_records,
    )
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
        status="completed" if final_output else "interrupted",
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
            args = str(block.get("input", {}))[:160]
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
            out_preview = str(raw_out)[:160]
            steps.append(
                SubagentStepSummary(
                    tool_name=name,
                    arguments_preview=args,
                    output_preview=out_preview,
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
        Canonical parent Claude session identifier.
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
