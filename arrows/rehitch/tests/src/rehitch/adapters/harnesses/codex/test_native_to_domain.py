import json
from pathlib import Path

import pytest

from rehitch.adapters.harnesses.codex import CodexAdapter
from rehitch.domain.schemas.events import SubagentRunEvent, UserMessageEvent

SESSION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
AGENT_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

type Record = dict[str, object]


def _tool(name: str, arguments: Record, output: Record) -> list[Record]:
    call: Record = {"type": "function_call", "call_id": name, "name": name, "arguments": json.dumps(arguments)}
    done: Record = {"type": "function_call_output", "call_id": name, "output": json.dumps(output)}
    return [{"type": "response_item", "payload": call}, {"type": "response_item", "payload": done}]


def _said(role: str, text: str) -> Record:
    content = [{"type": "input_text", "text": text}]
    return {"type": "response_item", "payload": {"type": "message", "role": role, "content": content}}


def _wait(state: object, agent_id: str = AGENT_ID) -> list[Record]:
    return _tool("wait_agent", {"targets": [agent_id]}, {"status": {agent_id: state}, "timed_out": False})


def _notify(state: object) -> list[Record]:
    body = json.dumps({"agent_path": AGENT_ID, "status": state})
    return [_said("user", f"<subagent_notification>\n{body}\n</subagent_notification>")]


def _read(tmp_path: Path, records: list[Record]) -> tuple[SubagentRunEvent, list[str]]:
    folder = tmp_path / "sessions" / "2026" / "12" / "07"
    folder.mkdir(parents=True)
    path = folder / f"rollout-2026-12-07T10-00-00-{SESSION_ID}.jsonl"
    start: list[Record] = [
        {"type": "session_meta", "payload": {"id": SESSION_ID, "cwd": "/workspace/demo"}},
        _said("user", "Check the pins."),
        *_tool("spawn_agent", {"message": "Inspect them."}, {"agent_id": AGENT_ID, "nickname": "Scout"}),
    ]
    path.write_text("".join(json.dumps(rec) + "\n" for rec in [*start, *records, _said("assistant", "Done.")]), encoding="utf-8")
    events = CodexAdapter(codex_home=tmp_path).read_session(str(path)).events
    (run,) = [event for event in events if isinstance(event, SubagentRunEvent)]
    return run, [event.text for event in events if isinstance(event, UserMessageEvent)]


NO_OUTPUT = "(no assistant output recorded)"


@pytest.mark.parametrize(
    ("records", "status", "output"),
    [
        pytest.param([], "interrupted", NO_OUTPUT, id="never waited for"),
        pytest.param(_wait({"completed": "All pinned."}), "completed", "All pinned.", id="completed"),
        pytest.param(_wait({"completed": None}), "completed", NO_OUTPUT, id="completed without a message"),
        pytest.param(_wait({"errored": "Out of credits."}), "failed", "Out of credits.", id="errored"),
        pytest.param(_wait("shutdown"), "killed", NO_OUTPUT, id="shut down"),
        pytest.param(_wait("running"), "interrupted", NO_OUTPUT, id="still running"),
        pytest.param(_wait("a state of a later version"), "interrupted", NO_OUTPUT, id="unknown state"),
        pytest.param(_wait({"completed": "Other."}, "cccccccc-cccc-4ccc-8ccc-cccccccccccc"), "interrupted", NO_OUTPUT, id="other run"),
        pytest.param(_notify({"completed": "All pinned."}), "completed", "All pinned.", id="notified"),
        pytest.param([*_wait({"completed": "All pinned."}), *_wait("shutdown")], "completed", "All pinned.", id="closed afterwards"),
        pytest.param([*_wait({"completed": "Half."}), *_wait("running")], "interrupted", "Half.", id="sent on again"),
        pytest.param([*_wait("running"), *_notify({"errored": "Lost."})], "failed", "Lost.", id="failed later"),
        pytest.param(_tool("wait_agent", {}, {"status": "odd", "timed_out": True}), "interrupted", NO_OUTPUT, id="odd result"),
    ],
)
def test_run_without_a_rollout_takes_the_state_codex_reported_last(
    tmp_path: Path, records: list[Record], status: str, output: str
) -> None:
    run, _ = _read(tmp_path, records)
    assert (run.status, run.final_output) == (status, output)


def test_notice_about_a_subagent_is_no_message_of_the_users(tmp_path: Path) -> None:
    _, prompts = _read(tmp_path, _notify({"completed": "All pinned."}))
    assert prompts == ["Check the pins."]


@pytest.mark.parametrize(
    "text",
    [
        "What does <subagent_notification> mean?",
        "<subagent_notification>not JSON</subagent_notification>",
        '<subagent_notification>{"agent_path": "/root/unknown", "status": "shutdown"}</subagent_notification>',
    ],
)
def test_text_that_only_looks_like_a_notice_stays(tmp_path: Path, text: str) -> None:
    run, prompts = _read(tmp_path, [_said("user", text)])
    assert prompts == ["Check the pins.", text]
    assert run.status == "interrupted"
