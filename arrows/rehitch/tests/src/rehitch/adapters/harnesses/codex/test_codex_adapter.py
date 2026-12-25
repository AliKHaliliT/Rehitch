import json
import shutil
from pathlib import Path

import pytest

from rehitch.adapters.filesystem import FileTransactionJournal
from rehitch.adapters.harnesses.claude import ClaudeAdapter
from rehitch.adapters.harnesses.codex import CodexAdapter
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import IHarnessAdapter
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp, ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.transfers import TransferOptions
from rehitch.services.transfer import TransferService
from rehitch.services.transfer.transfer_service import verify_round_trip

FIXTURES_ROOT = Path(__file__).resolve().parents[5] / "fixtures"


def _copy_fixtures(tmp_path: Path) -> tuple[Path, Path]:
    claude_home = tmp_path / "claude_home"
    codex_home = tmp_path / "codex_home"
    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    shutil.copytree(FIXTURES_ROOT / "codex", codex_home)
    return claude_home, codex_home


def test_codex_reads_legacy_and_paginated_and_rejects_ordinal_gap(tmp_path: Path) -> None:
    claude_home, codex_home = _copy_fixtures(tmp_path)
    archives = tmp_path / "archives"
    codex = CodexAdapter(codex_home=codex_home)
    claude = ClaudeAdapter(claude_home=claude_home)

    all_listed = codex.list_sessions()
    top_level = [d for d in all_listed if not d.is_subagent]
    subagents = [d for d in all_listed if d.is_subagent]
    assert {d.session_id for d in top_level} == {
        "22222222-2222-4222-8222-222222222222",
        "44444444-4444-4444-8444-444444444444",
    }
    assert len(subagents) == 1

    legacy = codex.read_session("22222222-2222-4222-8222-222222222222")
    assert legacy.title == "Codex Build Setup"
    assert len([ev for ev in legacy.events if isinstance(ev, UserMessageEvent)]) == 2
    assert any(isinstance(ev, StateSwitchEvent) and ev.switch_type == "model" and ev.new_value == "gpt-5.3-codex" for ev in legacy.events)
    assert any(isinstance(ev, StateSwitchEvent) and ev.switch_type == "reasoning_effort" and ev.new_value == "high" for ev in legacy.events)
    assert any(isinstance(ev, ReasoningSummaryEvent) and "Scanned pyproject settings" in ev.summary_text and ev.opaque_signature_omitted for ev in legacy.events)
    assert any(isinstance(ev, ArtifactSnapshotEvent) and ev.artifact_kind == "plan" for ev in legacy.events)
    assert any(isinstance(ev, SubagentRunEvent) and ev.subagent_id == "33333333-3333-4333-8333-333333333333" for ev in legacy.events)
    assert any(isinstance(ev, MemorySnapshotEvent) for ev in legacy.events)

    paginated = codex.read_session("44444444-4444-4444-8444-444444444444")
    assert [ev.text for ev in paginated.events if isinstance(ev, UserMessageEvent)] == [
        "Check paginated stream parsing."
    ]

    bad_paginated = tmp_path / "bad_paginated.jsonl"
    bad_paginated.write_text(
        '{"ordinal":0,"type":"session_meta","payload":{"history_mode":"paginated"}}\n'
        '{"ordinal":2,"type":"event_msg","payload":{"type":"user_message","message":"skip"}}\n',
        encoding="utf-8",
    )
    with pytest.raises(CorruptSessionError):
        codex.read_session(str(bad_paginated))

    adapters: dict[HarnessId, IHarnessAdapter] = {"claude": claude, "codex": codex}
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    to_claude = service.transfer(
        "22222222-2222-4222-8222-222222222222",
        "codex",
        TransferOptions(target_harness="claude"),
    )
    assert to_claude.verification.verified is True
    assert "ENCRYPTED-CODEX-SECRET-BLOB" not in Path(to_claude.target_path).read_text(encoding="utf-8")

    self_codex = service.transfer(
        "22222222-2222-4222-8222-222222222222",
        "codex",
        TransferOptions(target_harness="codex", sync_memories=True),
    )
    assert self_codex.verification.verified is True
    assert "ENCRYPTED-CODEX-SECRET-BLOB" not in Path(self_codex.target_path).read_text(encoding="utf-8")


def test_codex_provider_strict_schema_repeated_messages_and_images(
    tmp_path: Path,
) -> None:
    import json

    from rehitch.domain.schemas.events import (
        AssistantMessageEvent,
        MediaAttachment,
        ToolExchangeEvent,
    )
    from rehitch.domain.schemas.provenance import OriginStamp, ProvenanceRef
    from rehitch.domain.schemas.sessions import CanonicalSession
    from rehitch.services.transfer.transfer_service import verify_round_trip

    claude_home, codex_home = _copy_fixtures(tmp_path)
    claude = ClaudeAdapter(claude_home=claude_home)
    codex = CodexAdapter(codex_home=codex_home)
    service = TransferService(
        adapters={"claude": claude, "codex": codex},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives"),
    )

    # C14: Claude -> Codex MUST write model_provider="openai" and NEVER emit "is_error" on function_call_output.
    c_to_codex = service.transfer(
        "11111111-1111-4111-8111-111111111111",
        "claude",
        TransferOptions(target_harness="codex"),
    )
    assert c_to_codex.verification.verified is True
    written_recs = [
        json.loads(line)
        for line in Path(c_to_codex.target_path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert written_recs[0]["payload"]["model_provider"] == "openai"
    for rec in written_recs:
        if rec.get("type") == "response_item" and rec["payload"].get("type") == "function_call_output":
            assert "is_error" not in rec["payload"]

    # C15 & C16: Repeated identical assistant text across a tool call, error tool round-trip, and image-only user prompt.
    ref = ProvenanceRef(source_harness="claude", source_session_id="rep-1", record_index=0)
    tricky_session = CanonicalSession(
        session_id="rep-1",
        source_harness="claude",
        source_path="/workspace/rep.jsonl",
        source_sha256="f" * 64,
        cwd="/workspace/demo",
        primary_model=None,
        events=(
            UserMessageEvent(
                text="",
                attachments=(MediaAttachment(mime_type="image/png", base64_data="aW1nZGF0YQ=="),),
                timestamp="2026-12-07T10:00:00.000Z",
                turn_index=0,
                provenance=ref,
            ),
            AssistantMessageEvent(text="Checking...", model="m1", timestamp="2026-12-07T10:00:01.000Z", turn_index=0, provenance=ref),
            ToolExchangeEvent(
                call_id="c_err",
                tool_name="Bash",
                source_harness="codex",
                arguments_json='{"cmd":"false"}',
                output_text="command failed",
                is_error=True,
                timestamp="2026-12-07T10:00:02.000Z",
                turn_index=0,
                provenance=ref,
            ),
            AssistantMessageEvent(text="Checking...", model="m1", timestamp="2026-12-07T10:00:03.000Z", turn_index=0, provenance=ref),
        ),
        raw_record_count=4,
    )
    journal = FileTransactionJournal(tmp_path / "archives2")
    origin = OriginStamp(
        source_harness="claude",
        source_session_id="rep-1",
        source_path="/workspace/rep.jsonl",
        transferred_at="2026-12-07T10:05:00.000Z",
    )
    written = codex.write_session(tricky_session, origin, TransferOptions(target_harness="codex"), journal)
    journal.commit()
    re_read = codex.read_session(written.primary_path)
    assert verify_round_trip(tricky_session, re_read, "codex").verified is True
    assert [ev.text for ev in re_read.events if isinstance(ev, AssistantMessageEvent)] == ["Checking...", "Checking..."]
    tool_evs = [ev for ev in re_read.events if isinstance(ev, ToolExchangeEvent)]
    assert len(tool_evs) == 1 and tool_evs[0].is_error is True and tool_evs[0].output_text == "command failed"
    user_evs = [ev for ev in re_read.events if isinstance(ev, UserMessageEvent)]
    assert len(user_evs) == 1 and len(user_evs[0].attachments) == 1


def test_codex_boilerplate_nested_thread_spawn_subagents_and_scoped_memories(tmp_path: Path) -> None:
    import json

    from rehitch.adapters.harnesses.codex.memory_io import read_codex_memories, sync_codex_memory_file

    _, codex_home = _copy_fixtures(tmp_path)
    codex = CodexAdapter(codex_home=codex_home)

    # C15 & H7 & H8: Real Codex boilerplate filtered, nested thread_spawn subagent linked ONLY to matching parent,
    # unlinked subagent NOT attached, custom_tool_call wrapped, and full UUID extracted from filename.
    roll_dir = codex_home / "sessions" / "2026" / "12" / "08"
    roll_dir.mkdir(parents=True, exist_ok=True)
    parent_uuid = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    child_uuid = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
    orphan_uuid = "cccccccc-dddd-4eee-8fff-000000000000"
    parent_file = roll_dir / f"rollout-2026-12-08T01-00-00-{parent_uuid}.jsonl"
    parent_file.write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {"timestamp": "2026-12-08T01:00:00.000Z", "type": "session_meta", "payload": {"cwd": "/workspace/app"}},
                {
                    "timestamp": "2026-12-08T01:00:01.000Z",
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": "<environment_context>\n<cwd>/workspace/app</cwd>\n</environment_context>"}],
                    },
                },
                {"timestamp": "2026-12-08T01:00:02.000Z", "type": "event_msg", "payload": {"type": "user_message", "message": "Patch file"}},
                {
                    "timestamp": "2026-12-08T01:00:03.000Z",
                    "type": "response_item",
                    "payload": {"type": "custom_tool_call", "call_id": "ap1", "name": "apply_patch", "input": "*** Begin Patch\n*** End Patch"},
                },
                {
                    "timestamp": "2026-12-08T01:00:04.000Z",
                    "type": "response_item",
                    "payload": {"type": "custom_tool_call_output", "call_id": "ap1", "output": "patched"},
                },
                {"timestamp": "2026-12-08T01:00:05.000Z", "type": "event_msg", "payload": {"type": "agent_message", "message": "Patched."}},
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    child_file = roll_dir / f"rollout-2026-12-08T01-00-02-{child_uuid}.jsonl"
    child_file.write_text(
        "\n".join(
            json.dumps(r)
            for r in [
                {
                    "timestamp": "2026-12-08T01:00:02.000Z",
                    "type": "session_meta",
                    "payload": {
                        "id": child_uuid,
                        "source": {"subagent": {"thread_spawn": {"parent_thread_id": parent_uuid, "agent_nickname": "PatchScout"}}},
                    },
                },
                {"timestamp": "2026-12-08T01:00:02.500Z", "type": "event_msg", "payload": {"type": "user_message", "message": "Check patch"}},
                {"timestamp": "2026-12-08T01:00:03.500Z", "type": "event_msg", "payload": {"type": "agent_message", "message": "Looks clean."}},
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    orphan_file = roll_dir / f"rollout-2026-12-08T01-00-03-{orphan_uuid}.jsonl"
    orphan_file.write_text(
        json.dumps({"timestamp": "2026-12-08T01:00:03.000Z", "type": "session_meta", "payload": {"id": orphan_uuid, "thread_source": "subagent"}})
        + "\n",
        encoding="utf-8",
    )
    parsed_parent = codex.read_session(str(parent_file))
    assert parsed_parent.session_id == parent_uuid
    assert [ev.text for ev in parsed_parent.events if isinstance(ev, UserMessageEvent)] == ["Patch file"]
    sub_runs = [ev for ev in parsed_parent.events if isinstance(ev, SubagentRunEvent)]
    assert [s.subagent_id for s in sub_runs] == [child_uuid]
    assert sub_runs[0].role_or_name == "PatchScout"

    # C17: Codex MEMORY.md reads ONLY matching sections and preserves other workspaces' rehitch fences on sync!
    mem_file = codex_home / "memories" / "MEMORY.md"
    mem_file.write_text(
        "## Repo Alpha\nNotes for /workspace/alpha.\n\n"
        "## Repo Beta\nSecret notes for /workspace/beta.\n\n"
        '<!-- rehitch:begin source=claude cwd="/workspace/other" -->\n### Keep Other\nOther workspace fence\n<!-- rehitch:end -->\n',
        encoding="utf-8",
    )
    alpha_mems = read_codex_memories(codex_home, "/workspace/alpha", "s1")
    assert len(alpha_mems) == 1
    assert "alpha" in alpha_mems[0].content
    assert "Secret notes" not in alpha_mems[0].content

    from rehitch.domain.schemas.memories import MemorySnapshotEvent
    from rehitch.domain.schemas.provenance import ProvenanceRef

    foreign_mem = MemorySnapshotEvent(
        scope="project",
        category="project",
        title="Claude Alpha Rule",
        content="Prefer strict typing in alpha.",
        source_path="/claude/projects/-workspace-alpha/memory/rules.md",
        provenance=ProvenanceRef(source_harness="claude", source_session_id="c1", record_index=0),
    )
    mem_journal = FileTransactionJournal(tmp_path / "archives3")
    sync_codex_memory_file(codex_home, "/workspace/alpha", "claude", [*alpha_mems, foreign_mem], mem_journal)
    mem_journal.commit()
    synced_text = mem_file.read_text(encoding="utf-8")
    assert "Other workspace fence" in synced_text
    assert 'cwd="/workspace/alpha"' in synced_text
    assert "Prefer strict typing in alpha." in synced_text
    assert synced_text.count("Notes for /workspace/alpha.") == 1


def test_codex_rollouts_and_subagent_cut_off_mid_record_keep_their_complete_records(tmp_path: Path) -> None:
    from rehitch.domain.schemas.events import AssistantMessageEvent

    _, codex_home = _copy_fixtures(tmp_path)
    day = codex_home / "sessions" / "2026" / "12" / "07"
    rollout = day / "rollout-2026-12-07T10-00-00-22222222-2222-4222-8222-222222222222.jsonl"
    lines = rollout.read_bytes().splitlines(keepends=True)
    rollout.write_bytes(b"".join(lines[:12]) + lines[12][:100])
    subagent = day / "rollout-2026-12-07T10-00-20-33333333-3333-4333-8333-333333333333.jsonl"
    paginated = day / "rollout-2026-12-07T10-05-00-44444444-4444-4444-8444-444444444444.jsonl"
    for path in (subagent, paginated):
        path.write_bytes(path.read_bytes().rstrip()[:-12])
    codex = CodexAdapter(codex_home=codex_home)

    legacy = codex.read_session("22222222-2222-4222-8222-222222222222")
    assert legacy.raw_record_count == 12
    assert [ev.text for ev in legacy.events if isinstance(ev, (UserMessageEvent, AssistantMessageEvent))] == [
        "Inspect build configuration and plan edits.",
        "Plan created on 5.2 medium.",
        "Finalize the rollout.",
    ]
    (run,) = [ev for ev in legacy.events if isinstance(ev, SubagentRunEvent)]
    assert run.prompt == "Inspect CI pins"
    assert [(step.tool_name, step.output_preview) for step in run.tool_steps] == [("read_file", "SHA pinned")]
    assert run.status == "interrupted"

    numbered = codex.read_session("44444444-4444-4444-8444-444444444444")
    assert [ev.text for ev in numbered.events if isinstance(ev, (UserMessageEvent, AssistantMessageEvent))] == [
        "Check paginated stream parsing."
    ]


def test_unreadable_codex_subagent_is_left_out_with_a_warning_that_never_quotes_it(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _, codex_home = _copy_fixtures(tmp_path)
    day = codex_home / "sessions" / "2026" / "12" / "07"
    subagent = day / "rollout-2026-12-07T10-00-20-33333333-3333-4333-8333-333333333333.jsonl"
    first, *rest = subagent.read_bytes().splitlines(keepends=True)
    subagent.write_bytes(b"".join([first, b'{"text":"PRIVATE\n', *rest]))

    parent = CodexAdapter(codex_home=codex_home).read_session("22222222-2222-4222-8222-222222222222")
    assert not any(isinstance(ev, SubagentRunEvent) for ev in parent.events)

    (warning,) = caplog.records
    assert (warning.name, warning.levelname) == ("rehitch.adapters.harnesses", "WARNING")
    assert str(subagent) in warning.getMessage()
    assert "line 2" in warning.getMessage()
    assert "PRIVATE" not in caplog.text


def test_codex_memory_fence_encodes_for_a_folder_with_an_undecodable_name(tmp_path: Path) -> None:
    from rehitch.adapters.harnesses.codex.memory_io import sync_codex_memory_file
    from rehitch.domain.schemas.provenance import ProvenanceRef

    memory = MemorySnapshotEvent(
        scope="project",
        category="project",
        title="Rule",
        content="Use Decimal.",
        source_path="/claude/memory/rule.md",
        provenance=ProvenanceRef(source_harness="claude", source_session_id="c1", record_index=0),
    )
    journal = FileTransactionJournal(tmp_path / "archives")

    written = sync_codex_memory_file(tmp_path / "codex", "/workspace-\udce9", "claude", [memory], journal)

    assert written is not None
    assert 'cwd="/workspace-\ufffd"' in Path(written).read_text(encoding="utf-8")


def test_codex_memories_of_a_project_with_the_same_folder_name_stay_out(tmp_path: Path) -> None:
    from rehitch.adapters.harnesses.codex.memory_io import read_codex_memories

    (tmp_path / "memories").mkdir()
    (tmp_path / "memories" / "MEMORY.md").write_text(
        """# Task Group: api of client A
applies_to: cwd=/work/client-a/api

## Task 1: api login of A

### keywords
- api, token of A

# Task Group: api of client B
applies_to: cwd=/work/client-b/api

## Task 1: api login of B

```sh
# run the api of B
make api
```

## Task 2: queue
Nothing here says where it belongs.

# General
Every api returns JSON.
""",
        encoding="utf-8",
    )
    carried = read_codex_memories(tmp_path, "/work/client-b/api", "s1")
    assert [mem.title for mem in carried] == ["Task Group: api of client B", "Task 1: api login of B", "General"]
    assert "make api" in carried[1].content
    assert not [mem for mem in carried if "of A" in mem.content]


def _shown_by_codex(message: str) -> str:
    # What Codex 0.180.0 keeps of a user message for the title and the preview of a session.
    return message.partition("## My request for Codex:")[2].strip() or message.strip()


@pytest.mark.parametrize(
    "request_text",
    [
        pytest.param("Fix the discount in app.py.", id="plain"),
        pytest.param("Fix it.\n\n## Steps\n1. Read app.py.", id="several paragraphs"),
        pytest.param("\n  indented first line", id="leading whitespace"),
    ],
)
def test_codex_titles_a_transferred_session_with_the_users_own_words(tmp_path: Path, request_text: str) -> None:
    ref = ProvenanceRef(source_harness="claude", source_session_id="title-1", record_index=0)
    note = MemorySnapshotEvent(
        scope="project",
        category="project",
        title="MEMORY.md",
        content="Discounts subtract.",
        source_path="/workspace/memory/MEMORY.md",
        turn_index=0,
        provenance=ref,
    )
    switch = StateSwitchEvent(switch_type="model", previous_value="m1", new_value="m2", turn_index=1, provenance=ref)
    session = CanonicalSession(
        session_id="title-1",
        source_harness="claude",
        source_path="/workspace/title.jsonl",
        source_sha256="f" * 64,
        cwd="/workspace/demo",
        primary_model="m1",
        events=(
            note,
            UserMessageEvent(text=request_text, turn_index=0, provenance=ref),
            AssistantMessageEvent(text="Fixed.", model="m1", turn_index=0, provenance=ref),
            switch,
            UserMessageEvent(text="Now add a test.", turn_index=1, provenance=ref),
        ),
        raw_record_count=5,
    )
    origin = OriginStamp(
        source_harness="claude",
        source_session_id="title-1",
        source_path="/workspace/title.jsonl",
        transferred_at="2026-12-07T10:05:00.000Z",
    )
    codex = CodexAdapter(codex_home=tmp_path / "codex_home")
    journal = FileTransactionJournal(tmp_path / "archives")
    written = codex.write_session(session, origin, TransferOptions(target_harness="codex"), journal)
    journal.commit()

    payloads = [json.loads(line)["payload"] for line in Path(written.primary_path).read_text(encoding="utf-8").splitlines()]
    shown = [_shown_by_codex(item["message"]) for item in payloads if item.get("type") == "user_message"]
    assert shown == [request_text.strip(), "Now add a test."]

    read_back = codex.read_session(written.primary_path)
    assert verify_round_trip(session, read_back, "codex").verified is True
    assert [ev.text for ev in read_back.events if isinstance(ev, UserMessageEvent)] == [request_text, "Now add a test."]
    assert [ev.content for ev in read_back.events if isinstance(ev, MemorySnapshotEvent)] == ["Discounts subtract."]


def test_request_heading_of_the_users_own_stays_in_a_codex_message(tmp_path: Path) -> None:
    folder = tmp_path / "sessions" / "2026" / "12" / "07"
    folder.mkdir(parents=True)
    session_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    path = folder / f"rollout-2026-12-07T10-00-00-{session_id}.jsonl"
    text = "## My request for Codex:\nFix the discount."
    message = {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}
    records = [
        {"type": "session_meta", "payload": {"id": session_id, "cwd": "/workspace/demo"}},
        {"type": "response_item", "payload": message},
    ]
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    events = CodexAdapter(codex_home=tmp_path).read_session(str(path)).events
    assert [event.text for event in events if isinstance(event, UserMessageEvent)] == [text]
