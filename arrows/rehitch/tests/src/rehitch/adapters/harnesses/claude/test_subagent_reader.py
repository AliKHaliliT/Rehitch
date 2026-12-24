import json
from pathlib import Path

import pytest

from rehitch.adapters.harnesses.claude.subagent_reader import read_claude_subagents

SESSION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

type Record = dict[str, object]


def _text(text: str) -> Record:
    return {"type": "text", "text": text}


def _call(call_id: str) -> Record:
    return {"type": "tool_use", "id": call_id, "name": "Grep", "input": {}}


def _user(*blocks: Record, **fields: object) -> Record:
    return {"type": "user", "message": {"role": "user", "content": list(blocks)}, **fields}


def _result(call_id: str) -> Record:
    return _user({"type": "tool_result", "tool_use_id": call_id, "content": "2 matches"})


def _assistant(*blocks: Record, **message: object) -> Record:
    return {"type": "assistant", "message": {"role": "assistant", "content": list(blocks), **message}}


def _api_error() -> Record:
    error = _assistant(_text("API Error: 529 overloaded"), model="<synthetic>", stop_reason="stop_sequence")
    return {**error, "isApiErrorMessage": True}


PROMPT = _user(_text("Inspect the locks."))
PARTIAL = _assistant(_text("Two of five files look clean."))
ANSWER = _assistant(_text("All locks are clean."), stop_reason="end_turn")
STOPPED = _user(_text("[Request interrupted by user for tool use]"))


def _write_run(root: Path, name: str, records: list[Record]) -> Path:
    path = root / SESSION_ID / "subagents" / f"agent-{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(rec) + "\n" for rec in records), encoding="utf-8")
    return path


def _status(root: Path, records: list[Record]) -> str:
    _write_run(root, "one", records)
    return read_claude_subagents(root / f"{SESSION_ID}.jsonl", SESSION_ID)["one"].status


@pytest.mark.parametrize(
    "records",
    [
        pytest.param([ANSWER], id="end-turn"),
        pytest.param([_assistant(_text("Clean."), stop_reason="stop_sequence")], id="stop-sequence"),
        pytest.param([_assistant(_text("Clean."))], id="no-stop-reason"),
        pytest.param([_assistant(_text("Clean."), stop_reason=None)], id="null-stop-reason"),
        pytest.param([{"type": "assistant", "message": {"content": "Clean."}}], id="plain-string"),
        pytest.param([_assistant(_text("Looking."), _call("a")), _result("a"), ANSWER], id="answered-call"),
        pytest.param([ANSWER, _user(_text("Caveat."), isMeta=True), {"type": "system"}], id="harness-notes-after-it"),
        pytest.param([_assistant(_call("a")), STOPPED, PROMPT, ANSWER], id="resumed-after-a-stopped-call"),
        pytest.param([_api_error(), PROMPT, ANSWER], id="resumed-after-an-api-error"),
    ],
)
def test_claude_subagent_that_ends_with_its_answer_is_completed(tmp_path: Path, records: list[Record]) -> None:
    assert _status(tmp_path, [PROMPT, *records]) == "completed"


@pytest.mark.parametrize(
    "records",
    [
        pytest.param([_assistant(_text("Looking."), _call("a"))], id="call-beside-the-text"),
        pytest.param([PARTIAL, _assistant(_call("a"))], id="call-after-the-text"),
        pytest.param([_assistant(_call("a")), PARTIAL], id="call-before-the-text"),
        pytest.param(
            [_assistant(_call("a")), _assistant(_call("b")), _result("a"), PARTIAL], id="one-of-two-calls-answered"
        ),
        pytest.param([PARTIAL, _assistant(_call("a")), _result("a")], id="result-without-an-answer"),
        pytest.param([PARTIAL, STOPPED], id="stopped-by-the-user"),
        pytest.param([_assistant(_text("[Request interrupted by user]"))], id="stop-marker-as-an-answer"),
        pytest.param(
            [PARTIAL, _assistant(_text("No response requested."), model="<synthetic>", stop_reason="stop_sequence")],
            id="text-the-harness-wrote",
        ),
        pytest.param([_assistant(_text("The first"), stop_reason="max_tokens")], id="output-limit"),
        pytest.param([_assistant(_text("Looking."), stop_reason="tool_use")], id="announced-call-never-written"),
        pytest.param([_assistant(_text("Looking."), stop_reason=["end_turn"])], id="stop-reason-of-another-shape"),
        pytest.param([PARTIAL, _assistant({"type": "thinking", "thinking": "Next"})], id="thinking-without-text"),
        pytest.param([ANSWER, PROMPT], id="unanswered-follow-up"),
        pytest.param([], id="unanswered-prompt"),
    ],
)
def test_claude_subagent_cut_off_after_some_text_is_never_completed(tmp_path: Path, records: list[Record]) -> None:
    assert _status(tmp_path, [PROMPT, *records]) == "interrupted"


def test_claude_subagent_file_without_any_message_is_read_as_interrupted(tmp_path: Path) -> None:
    assert _status(tmp_path, [{"type": "system"}]) == "interrupted"


def test_claude_subagent_that_ends_on_an_api_error_failed(tmp_path: Path) -> None:
    assert _status(tmp_path, [PROMPT, PARTIAL, _api_error()]) == "failed"


def test_unreadable_claude_subagent_is_left_out_with_a_warning_that_never_quotes_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _write_run(tmp_path, "good", [PROMPT, ANSWER])
    bad = _write_run(tmp_path, "bad", [PROMPT, ANSWER])
    first, last = bad.read_bytes().splitlines(keepends=True)
    bad.write_bytes(first + b'{"text":"PRIVATE\n' + last)

    assert list(read_claude_subagents(tmp_path / f"{SESSION_ID}.jsonl", SESSION_ID)) == ["good"]

    (warning,) = caplog.records
    assert (warning.name, warning.levelname) == ("rehitch.adapters.harnesses", "WARNING")
    assert str(bad) in warning.getMessage()
    assert "line 2" in warning.getMessage()
    assert "PRIVATE" not in caplog.text
