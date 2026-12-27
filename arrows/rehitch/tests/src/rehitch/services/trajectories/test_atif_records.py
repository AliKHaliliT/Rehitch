import base64
import io
import json
import tarfile
from compression import zstd
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

import pytest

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
from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.trajectories import AtifDocument, build_atif_document, name_atif_file, pack_atif_file

REF = ProvenanceRef(source_harness="codex", source_session_id="s", record_index=0)
NOW = datetime(2026, 12, 26, 12, tzinfo=UTC)
PNG = b"\x89PNG picture"


def _at(second: int) -> str:
    return f"2026-12-26T10:00:{second:02d}Z"


def _call(call_id: str, start: int | None, end: int | None, **fields: Any) -> ToolExchangeEvent:
    given = {"arguments_json": '{"command": "ls"}', "output_text": f"out {call_id}", **fields}
    return ToolExchangeEvent(
        call_id=call_id, tool_name="shell", source_harness="codex", turn_index=0, provenance=REF,
        timestamp=_at(start) if start is not None else None, completed_at=_at(end) if end is not None else None, **given,
    )


def _said(text: str, second: int, model: str | None = "m1") -> AssistantMessageEvent:
    return AssistantMessageEvent(text=text, model=model, timestamp=_at(second), turn_index=0, provenance=REF)


def _asked(text: str, second: int, *files: MediaAttachment) -> UserMessageEvent:
    return UserMessageEvent(text=text, attachments=files, timestamp=_at(second), turn_index=0, provenance=REF)


def _build(*events: TimelineEvent, with_files: bool = False) -> AtifDocument:
    session = CanonicalSession(
        session_id="s", source_harness="codex", source_path="/s", source_sha256="a" * 64, cwd="/shop", title="Shop",
        primary_model="m1", git_branch="main", cli_version="0.99", events=events, raw_record_count=1,
    )
    return build_atif_document(session, NOW, with_files=with_files)


def _steps(document: AtifDocument, trajectory: str = "s") -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = json.loads(json.dumps(document.records))
    return [r["step"] for r in records if r["type"] == "step" and r["trajectory_id"] == trajectory]


def test_step_ends_where_the_model_answers_again() -> None:
    thought = ReasoningSummaryEvent(summary_text="Look first", timestamp=_at(2), turn_index=0, provenance=REF)
    steps = _steps(_build(
        _asked("Fix it", 1), thought, _said("Looking", 3), _call("a", 4, 7), _call("b", 5, 6), _call("c", 8, 9), _said("Done", 10)
    ))
    assert [(step["step_id"], step["source"], [a["action_id"] for a in step.get("actions", [])]) for step in steps] == [
        (1, "user", []), (2, "agent", ["a", "b"]), (3, "agent", ["c"]), (4, "agent", []),
    ]
    assert steps[1]["content"] == [
        {"type": "reasoning", "reasoning": {"text": "Look first", "summarized": True}},
        {"type": "text", "text": "Looking"},
        {"type": "action", "action_id": "a"},
        {"type": "action", "action_id": "b"},
    ]
    assert (steps[1]["start_time"], steps[1]["end_time"]) == ("2026-12-26T10:00:02.000Z", "2026-12-26T10:00:07.000Z")
    assert steps[1]["actions"][0]["output"] == [{"type": "text", "text": "out a"}]


def test_header_adds_up_and_the_manifest_says_the_same() -> None:
    records = _build(_asked("Fix it", 1), _call("a", 2, 3), _said("Done", 5, "m2")).records
    meta, root = records[0]["meta"], records[1]["trajectory"]
    assert isinstance(meta, dict)
    assert isinstance(root, dict)
    assert (meta["schema_version"], meta["document_type"], meta["create_time"]) == ("ATIF-v2.0", "trajectories", "2026-12-26T12:00:00.000Z")
    assert (root["step_count"], root["first_step_id"], root["ancestor_trajectory_ids"]) == (3, 1, [])
    assert root["final_metrics"] == {"total_steps": 3, "total_llm_calls": 1, "total_duration_ms": 4000}
    assert root["agent"] == {"name": "codex-cli", "version": "0.99", "model": {"name": "m1"}}
    assert root["environments"] == [{"cwd": "/shop", "vcs": {"system": "git", "branch": "main"}}]
    short = meta["manifest"]["trajectories"][0]["trajectory"]
    assert short == {name: root[name] for name in short}
    assert [step.get("model") for step in _steps(_build(_said("One", 1), _call("a", 2, 3), _said("Two", 5, "m2")))] == [None, {"name": "m2"}]


def test_subagent_is_a_trajectory_of_its_own() -> None:
    run = SubagentRunEvent(
        subagent_id="s", role_or_name="reviewer", model="small", prompt="Review", status="killed", final_output="Fine",
        tool_steps=(SubagentStepSummary(tool_name="Read", arguments_preview="a.py", output_preview="x", is_error=True),),
        timestamp=_at(2), completed_at=_at(4), turn_index=0, provenance=REF,
    )
    document = _build(_asked("Go", 1), run)
    root, child = (r["trajectory"] for r in document.records if r["type"] == "trajectory")
    assert isinstance(root, dict)
    assert isinstance(child, dict)
    assert root["child_trajectory_ids"] == ["s#2"]
    assert (child["parent_trajectory_id"], child["parent_reason"], child["parent_step_id"], child["status"]) == ("s", "subagent", 1, "cancelled")
    assert (child["ancestor_trajectory_ids"], child["trajectory_depth"]) == (["s"], 1)
    steps = _steps(document, "s#2")
    assert [step["source"] for step in steps] == ["user", "agent", "agent"]
    action = steps[1]["actions"][0]
    assert (action["arguments"], action["errored"], set(action["modified_fields"])) == ({"preview": "a.py"}, True, {"arguments", "output"})


def test_compaction_names_the_steps_it_replaces_and_the_rest_travels_as_an_extension() -> None:
    compaction = CompactionEvent(summary_text="Short", recent_context="Tail", auto=False, timestamp=_at(3), turn_index=0, provenance=REF)
    switch = StateSwitchEvent(switch_type="agent_mode", new_value="plan", turn_index=0, provenance=REF)
    document = _build(_asked("One", 1), _said("Two", 2), compaction, switch)
    assert _steps(document)[2]["compaction"] == {
        "trigger": "manual", "boundary": "replace", "summary": "Short\n\nTail", "step_id_start": 1, "step_id_end": 2,
    }
    extension = document.records[-1]["extension"]
    assert isinstance(extension, dict)
    assert extension["data"] == {"after_step_id": 3, "kind": "state_switch", "switch_type": "agent_mode", "new_value": "plan"}


@pytest.mark.parametrize(
    ("raw", "arguments"),
    [('{"a": 1}', {"a": 1}), ("[1]", {"input": [1]}), ("ls -l", {"input": "ls -l"}), ('{"a": NaN}', {"input": '{"a": NaN}'})],
)
def test_arguments_are_always_an_object_and_repeated_call_ids_stay_apart(raw: str, arguments: dict[str, object]) -> None:
    document = _build(_call("a", None, None, arguments_json=raw), _said("x", 1), _call("a", None, None, arguments_json=raw, is_error=True))
    first, second = (action for step in _steps(document) for action in step.get("actions", []))
    assert (first["action_id"], second["action_id"]) == ("a", "a#2")
    assert first["arguments"] == arguments
    assert ("errored" in first, second["errored"]) == (False, True)


def test_archive_holds_the_lines_first_and_every_file_under_its_digest() -> None:
    picture = MediaAttachment(mime_type="image/png", base64_data=base64.b64encode(PNG).decode(), filename="a.png")
    paper = MediaAttachment(mime_type="application/pdf", base64_data=base64.b64encode(b"%PDF").decode())
    broken = MediaAttachment(mime_type="image/png", base64_data="***", filename="b.png")
    document = _build(_asked("See \u00e9", 1, picture, paper, broken), with_files=True)
    digest = sha256(PNG).hexdigest()
    content = _steps(document)[0]["content"]
    assert [part["type"] for part in content] == ["text", "image", "document", "text"]
    place = f"blobs/sha256/{digest[:2]}/{digest}"
    assert content[1]["source"] == {
        "digest": f"urn:sha256:{digest}", "uri": place, "media_type": "image/png", "filename": "a.png", "size_bytes": len(PNG),
    }
    packed = pack_atif_file("x.atif.tar.zst", document)
    assert packed == pack_atif_file("x.atif.tar.zst", document)
    with tarfile.open(fileobj=io.BytesIO(zstd.decompress(packed))) as archive:
        names = archive.getnames()
        stored = archive.extractfile(place)
        assert stored is not None
        assert stored.read() == PNG
    assert (names[0], len(names)) == ("atif.jsonl", 3)
    lines = pack_atif_file("x.atif.jsonl", _build(_asked("See \u00e9", 1, picture))).decode("utf-8").splitlines()
    assert "uri" not in json.loads(lines[-1])["step"]["content"][1]["source"]


def test_ending_follows_the_files_unless_the_user_chose_one() -> None:
    assert name_atif_file("a", holds_files=True) == "a.atif.tar.zst"
    assert name_atif_file("a.b", holds_files=False) == "a.b.atif.jsonl"
    assert name_atif_file("a.jsonl", holds_files=True) == "a.jsonl"
