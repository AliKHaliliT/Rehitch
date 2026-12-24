import json
from pathlib import Path

import pytest

from rehitch.adapters.harnesses.codex.subagent_reader import read_codex_subagents

PARENT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

type Record = dict[str, object]


def _event(kind: str, **fields: object) -> Record:
    return {"type": "event_msg", "payload": {"type": kind, **fields}}


def _item(kind: str, **fields: object) -> Record:
    return {"type": "response_item", "payload": {"type": kind, **fields}}


def _message(role: str, text: str) -> Record:
    return _item("message", role=role, content=[{"type": "output_text", "text": text}])


def _paged(kind: str, text: str) -> Record:
    return _event("item_completed", item={"type": kind, "content": [{"type": "Text", "text": text}]})


def _call(call_id: str, kind: str = "function_call") -> Record:
    return _item(kind, call_id=call_id, name="read_file")


def _output(call_id: str, kind: str = "function_call_output") -> Record:
    return _item(kind, call_id=call_id, output="ok")


PROMPT = _event("user_message", message="Inspect the pins.")
TEXT = _event("agent_message", message="Two of five files look pinned.")


def _write_rollout(day: Path, name: str, agent_id: str, records: list[Record]) -> Path:
    meta = {"id": agent_id, "thread_source": "subagent", "parent_thread_id": PARENT_ID}
    path = day / f"rollout-{name}.jsonl"
    lines = [{"type": "session_meta", "payload": meta}, *records]
    path.write_text("".join(json.dumps(rec) + "\n" for rec in lines), encoding="utf-8")
    return path


def _status(day: Path, records: list[Record]) -> str:
    _write_rollout(day, "child", "child", records)
    (run,) = read_codex_subagents(day / "rollout-parent.jsonl", PARENT_ID)
    return run.status


@pytest.mark.parametrize(
    "records",
    [
        pytest.param([TEXT], id="event"),
        pytest.param([_message("assistant", "Pinned.")], id="response-item"),
        pytest.param([_paged("AgentMessage", "Pinned.")], id="paginated-item"),
        pytest.param([TEXT, _event("task_complete")], id="task-complete"),
        pytest.param([TEXT, _event("turn_complete")], id="turn-complete"),
        pytest.param([_call("a"), _output("a"), TEXT], id="answered-call"),
        pytest.param(
            [_call("a", "custom_tool_call"), _output("a", "custom_tool_call_output"), TEXT], id="answered-custom-call"
        ),
        pytest.param([TEXT, _event("token_count"), _item("ghost_snapshot"), _event("stream_error")], id="notes-after-it"),
        pytest.param([TEXT, _message("developer", "Mode."), _message("assistant", "")], id="no-text-after-it"),
        pytest.param([_call("a"), _event("turn_aborted"), PROMPT, TEXT], id="resumed-after-an-abort"),
        pytest.param([_event("error"), PROMPT, TEXT], id="resumed-after-an-error"),
    ],
)
def test_codex_subagent_that_ends_with_its_answer_is_completed(tmp_path: Path, records: list[Record]) -> None:
    assert _status(tmp_path, [PROMPT, *records]) == "completed"


@pytest.mark.parametrize(
    "records",
    [
        pytest.param([TEXT, _call("a")], id="call-after-the-text"),
        pytest.param([_call("a"), TEXT], id="call-before-the-text"),
        pytest.param([_call("a", "custom_tool_call"), TEXT], id="custom-call-before-the-text"),
        pytest.param([_call("a"), _call("b"), _output("a"), TEXT], id="one-of-two-calls-answered"),
        pytest.param([TEXT, _call("a"), _output("a")], id="output-without-an-answer"),
        pytest.param([TEXT, _call("a"), _output("a"), _event("task_complete")], id="complete-without-an-answer"),
        pytest.param([TEXT, _call("a"), _output("a"), _message("assistant", "")], id="empty-answer"),
        pytest.param([TEXT, _item("web_search_call")], id="search-after-the-text"),
        pytest.param([TEXT, _item("reasoning")], id="reasoning-after-the-text"),
        pytest.param([TEXT, _event("turn_aborted", reason="interrupted")], id="aborted"),
        pytest.param([TEXT, PROMPT], id="unanswered-event"),
        pytest.param([TEXT, _message("user", "And the rest?")], id="unanswered-response-item"),
        pytest.param([TEXT, _paged("UserMessage", "And the rest?")], id="unanswered-paginated-item"),
        pytest.param([], id="unanswered-prompt"),
    ],
)
def test_codex_subagent_cut_off_after_some_text_is_never_completed(tmp_path: Path, records: list[Record]) -> None:
    assert _status(tmp_path, [PROMPT, *records]) == "interrupted"


@pytest.mark.parametrize("after", [[], [_event("task_complete")]], ids=["last", "before-task-complete"])
def test_codex_subagent_that_ends_on_an_error_failed(tmp_path: Path, after: list[Record]) -> None:
    assert _status(tmp_path, [PROMPT, TEXT, _event("error", message="usage limit"), *after]) == "failed"


def test_second_codex_rollout_of_one_subagent_is_left_out_with_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _write_rollout(tmp_path, "1", "same", [PROMPT, TEXT])
    second = _write_rollout(tmp_path, "2", "same", [PROMPT, _event("agent_message", message="PRIVATE")])
    _write_rollout(tmp_path, "3", "other", [PROMPT, TEXT])

    runs = read_codex_subagents(tmp_path / "rollout-parent.jsonl", PARENT_ID)

    assert [(run.subagent_id, run.final_output) for run in runs] == [
        ("same", "Two of five files look pinned."),
        ("other", "Two of five files look pinned."),
    ]
    (warning,) = caplog.records
    assert (warning.name, warning.levelname) == ("rehitch.adapters.harnesses", "WARNING")
    assert str(second) in warning.getMessage()
    assert "PRIVATE" not in caplog.text
