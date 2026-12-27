import json
import shutil
from pathlib import Path

import pytest

from rehitch.adapters.filesystem import FileTransactionJournal
from rehitch.adapters.harnesses.claude import ClaudeAdapter
from rehitch.adapters.harnesses.claude.graph_walker import extract_active_records
from rehitch.adapters.harnesses.codex import CodexAdapter
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import IHarnessAdapter
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    InterruptedTurnEvent,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    ToolExchangeEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.transfers import TransferOptions
from rehitch.services.transfer import TransferService

FIXTURES_ROOT = Path(__file__).resolve().parents[5] / "fixtures"


def _copy_fixtures(tmp_path: Path) -> tuple[Path, Path]:
    claude_home = tmp_path / "claude_home"
    codex_home = tmp_path / "codex_home"
    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    shutil.copytree(FIXTURES_ROOT / "codex", codex_home)
    return claude_home, codex_home


def test_claude_graph_walker_compact_loop_safe_and_detects_real_cycle() -> None:
    loop_records: list[dict[str, object]] = [
        {"type": "user", "uuid": "u1", "parentUuid": None},
        {"type": "system", "subtype": "compact_boundary", "uuid": "c1", "parentUuid": "c1", "logicalParentUuid": "u1"},
        {"type": "assistant", "uuid": "a1", "parentUuid": "c1"},
    ]
    walked = extract_active_records(loop_records)
    assert [r["uuid"] for r in walked] == ["u1", "c1", "a1"]

    bad_cycle: list[dict[str, object]] = [
        {"type": "user", "uuid": "x", "parentUuid": "y"},
        {"type": "assistant", "uuid": "y", "parentUuid": "x"},
    ]
    with pytest.raises(CorruptSessionError):
        extract_active_records(bad_cycle)


def test_claude_reads_branched_session_and_transfers_bidirectionally_with_codex(
    tmp_path: Path,
) -> None:
    claude_home, codex_home = _copy_fixtures(tmp_path)
    archives = tmp_path / "archives"
    claude = ClaudeAdapter(claude_home=claude_home)
    codex = CodexAdapter(codex_home=codex_home)

    listed = claude.list_sessions()
    assert len(listed) == 1
    assert listed[0].session_id == "11111111-1111-4111-8111-111111111111"
    assert listed[0].title == "Claude Fix Auth & Lock"

    parsed = claude.read_session(listed[0].source_path)
    assistants = [ev.text for ev in parsed.events if isinstance(ev, AssistantMessageEvent)]
    assert "ABANDONED_RETRY_TEXT" not in " ".join(assistants)
    assert any("Verified lock ordering across modules" in ev.summary_text for ev in parsed.events if isinstance(ev, ReasoningSummaryEvent))
    assert any(isinstance(ev, StateSwitchEvent) and ev.new_value == "claude-opus-4-5" for ev in parsed.events)
    assert any(isinstance(ev, SubagentRunEvent) and ev.subagent_id == "sub01" for ev in parsed.events)
    assert any(isinstance(ev, ArtifactSnapshotEvent) and ev.artifact_kind == "todo_list" for ev in parsed.events)
    assert any(isinstance(ev, ArtifactSnapshotEvent) and ev.artifact_kind == "plan" for ev in parsed.events)
    assert any(isinstance(ev, CompactionEvent) for ev in parsed.events)
    assert len([ev for ev in parsed.events if isinstance(ev, MemorySnapshotEvent)]) == 2

    adapters: dict[HarnessId, IHarnessAdapter] = {"claude": claude, "codex": codex}
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    to_codex = service.transfer(
        listed[0].session_id,
        "claude",
        TransferOptions(target_harness="codex", sync_memories=True),
    )
    assert to_codex.verification.verified is True
    assert to_codex.counts.interrupted_events_trimmed == 1
    assert to_codex.counts.opaque_signatures_stripped == 2
    codex_text = Path(to_codex.target_path).read_text(encoding="utf-8")
    assert "sig-secret-claude-123" not in codex_text
    assert "OPAQUE_CLAUDE_BLOB" not in codex_text
    assert "rehitch__claude__Agent" in codex_text

    re_read_codex = codex.read_session(to_codex.target_path)
    assert any(isinstance(ev, InterruptedTurnEvent) and ev.partial_tool_name == "Bash" for ev in re_read_codex.events)

    back_to_claude = service.transfer(
        to_codex.target_session_id,
        "codex",
        TransferOptions(target_harness="claude", sync_memories=True),
    )
    assert back_to_claude.verification.verified is True
    claude_back_text = Path(back_to_claude.target_path).read_text(encoding="utf-8")
    assert claude_back_text.count("rehitch__claude__") == 0

    mem_file = Path(back_to_claude.sidecar_paths[-1])
    assert len(mem_file.read_text(encoding="utf-8").splitlines()) <= 195
    assert len(mem_file.read_bytes()) <= 24_000
    assert any(Path(p).suffix == ".json" and json.loads(Path(p).read_text(encoding="utf-8")) for p in back_to_claude.sidecar_paths if p.endswith(".json"))


def test_claude_transcript_session_id_cannot_send_the_subagent_lookup_outside_its_project(tmp_path: Path) -> None:
    claude_home, _ = _copy_fixtures(tmp_path)
    session_id = "11111111-1111-4111-8111-111111111111"
    project = claude_home / "projects" / "-workspace-demo"
    planted = tmp_path / "outside" / "subagents"
    planted.mkdir(parents=True)
    shutil.copy(project / session_id / "subagents" / "agent-sub01.jsonl", planted / "agent-sub01.jsonl")
    transcript = project / f"{session_id}.jsonl"
    with transcript.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"type": "custom-title", "customTitle": "T", "sessionId": "../../../outside"}) + "\n")

    parsed = ClaudeAdapter(claude_home=claude_home).read_session(str(transcript))
    assert parsed.session_id == "../../../outside"
    assert not any(isinstance(ev, SubagentRunEvent) for ev in parsed.events)


def test_claude_sync_memory_bounds_long_entries(tmp_path: Path) -> None:
    claude_home, _ = _copy_fixtures(tmp_path)
    archives = tmp_path / "archives"
    claude = ClaudeAdapter(claude_home=claude_home)
    src_mem_path = claude_home / "projects" / "-workspace-demo" / "memory" / "MEMORY.md"
    src_mem_path.write_text("\n".join(f"Long line {i}" for i in range(250)), encoding="utf-8")

    target_mem_path = claude_home / "projects" / "-workspace-target" / "memory" / "MEMORY.md"
    target_mem_path.parent.mkdir(parents=True, exist_ok=True)
    target_mem_path.write_text("# User Notes\nKeep this untouched.\n", encoding="utf-8")

    service = TransferService(
        adapters={"claude": claude},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )
    same_ws = service.transfer(
        "11111111-1111-4111-8111-111111111111",
        "claude",
        TransferOptions(target_harness="claude", sync_memories=True),
    )
    assert same_ws.verification.verified is True
    assert len(src_mem_path.read_text(encoding="utf-8").splitlines()) == 250

    outcome = service.transfer(
        "11111111-1111-4111-8111-111111111111",
        "claude",
        TransferOptions(target_harness="claude", cwd_override="/workspace/target", sync_memories=True),
    )
    assert outcome.verification.verified is True
    target_text = target_mem_path.read_text(encoding="utf-8")
    assert "# User Notes\nKeep this untouched." in target_text
    assert "<!-- rehitch:begin source=claude -->" in target_text
    assert "<!-- rehitch:end -->" in target_text
    assert len(target_text.splitlines()) <= 195
    assert len(target_mem_path.read_bytes()) <= 24_000


def test_claude_graph_walker_preserved_segment_and_is_meta_tail() -> None:
    # C12: Detached system turn_duration and isMeta tail records must NOT hide the real assistant leaf.
    records: list[dict[str, object]] = [
        {"type": "user", "uuid": "u1", "parentUuid": None},
        {"type": "assistant", "uuid": "a1", "parentUuid": "u1"},
        {"type": "system", "subtype": "turn_duration", "uuid": "s_detached", "parentUuid": None},
        {"type": "user", "uuid": "u_meta", "parentUuid": "s_detached", "isMeta": True},
    ]
    walked = extract_active_records(records)
    assert [r["uuid"] for r in walked] == ["u1", "a1"]

    # C12: compact_boundary with preservedSegment back-edge into visited stops cleanly without CorruptSessionError.
    preserved_records: list[dict[str, object]] = [
        {"type": "user", "uuid": "u1", "parentUuid": None},
        {
            "type": "system",
            "subtype": "compact_boundary",
            "uuid": "cb1",
            "parentUuid": None,
            "logicalParentUuid": "a2",
            "compactMetadata": {"preservedSegment": {"headUuid": "u1", "tailUuid": "a2"}},
        },
        {"type": "user", "uuid": "u2", "parentUuid": "cb1"},
        {"type": "assistant", "uuid": "a2", "parentUuid": "u2"},
    ]
    walked_ps = extract_active_records(preserved_records)
    assert [r["uuid"] for r in walked_ps] == ["cb1", "u2", "a2"]


def test_claude_exit_plan_mode_anthropic_api_compliance_and_post_resume_sidecars(tmp_path: Path) -> None:
    import re

    from rehitch.domain.schemas.events import MediaAttachment, ToolExchangeEvent, UserMessageEvent
    from rehitch.domain.schemas.provenance import OriginStamp, ProvenanceRef
    from rehitch.domain.schemas.sessions import CanonicalSession
    from rehitch.services.transfer.transfer_service import verify_round_trip

    claude_home, codex_home = _copy_fixtures(tmp_path)
    claude = ClaudeAdapter(claude_home=claude_home)

    # H8: Claude owns_path must NOT hijack a Codex rollout JSONL file.
    codex_file = next((codex_home / "sessions").rglob("rollout-*.jsonl"))
    assert not claude.owns_path(str(codex_file))

    # H6: ExitPlanMode inline plan and Write to plans/*.md (including Windows CRLF) are extracted as plan artifacts.
    plan_file = claude_home / "plans" / "ref-plan.md"
    plan_file.write_bytes(b"# Referenced Plan File\r\nStep 1")
    sid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    proj_dir = claude_home / "projects" / "-workspace-demo"
    sess_file = proj_dir / f"{sid}.jsonl"
    sess_lines = [
        {
            "type": "user",
            "uuid": "u1",
            "parentUuid": None,
            "sessionId": sid,
            "cwd": "/workspace/demo",
            "timestamp": "2026-12-07T10:00:00.000Z",
            "message": {"role": "user", "content": "Create a plan"},
        },
        {
            "type": "assistant",
            "uuid": "a1",
            "parentUuid": "u1",
            "sessionId": sid,
            "cwd": "/workspace/demo",
            "timestamp": "2026-12-07T10:00:05.000Z",
            "message": {
                "role": "assistant",
                "model": "claude-sonnet-4-5",
                "content": [
                    {"type": "tool_use", "id": "tu_w", "name": "Write", "input": {"file_path": str(plan_file)}},
                    {"type": "tool_use", "id": "tu_e", "name": "ExitPlanMode", "input": {"plan": "# Inline ExitPlanMode"}},
                ],
            },
        },
        {
            "type": "user",
            "uuid": "u2",
            "parentUuid": "a1",
            "sessionId": sid,
            "cwd": "/workspace/demo",
            "timestamp": "2026-12-07T10:00:06.000Z",
            "message": {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "tu_w", "content": "ok"},
                    {"type": "tool_result", "tool_use_id": "tu_e", "content": "approved"},
                ],
            },
        },
        {
            "type": "assistant",
            "uuid": "a2",
            "parentUuid": "u2",
            "sessionId": sid,
            "cwd": "/workspace/demo",
            "timestamp": "2026-12-07T10:00:10.000Z",
            "message": {"role": "assistant", "model": "<synthetic>", "content": [{"type": "text", "text": "Ready."}]},
        },
    ]
    sess_file.write_text("\n".join(json.dumps(r) for r in sess_lines) + "\n", encoding="utf-8")
    parsed = claude.read_session(str(sess_file))
    plan_bodies = [ev.content for ev in parsed.events if isinstance(ev, ArtifactSnapshotEvent) and ev.artifact_kind == "plan"]
    assert "# Referenced Plan File\nStep 1" in plan_bodies
    assert "# Inline ExitPlanMode" in plan_bodies
    assert all(ev.model is None or not ev.model.startswith("<") for ev in parsed.events if isinstance(ev, AssistantMessageEvent))

    # C13 & C16: Written Claude JSONL shares assistant message.id across text + tool_use, sanitizes call_id,
    # omits empty text blocks with attachments, sets compact_boundary parentUuid=None, and preserves A->B->A->B switches.
    ref = ProvenanceRef(source_harness="codex", source_session_id="src-c13", record_index=0)
    tricky = CanonicalSession(
        session_id="src-c13",
        source_harness="codex",
        source_path="/workspace/src.jsonl",
        source_sha256="e" * 64,
        cwd="/workspace/demo",
        primary_model=None,
        events=(
            UserMessageEvent(
                text="",
                attachments=(MediaAttachment(mime_type="image/png", base64_data="aW1n"),),
                timestamp="2026-12-07T10:00:00.000Z",
                turn_index=0,
                provenance=ref,
            ),
            AssistantMessageEvent(text="Running check.", model="m-a", timestamp="2026-12-07T10:00:01.000Z", turn_index=0, provenance=ref),
            ToolExchangeEvent(
                call_id="bad/call:id#with spaces!" + ("x" * 60),
                tool_name="Read",
                source_harness="claude",
                arguments_json="{}",
                output_text="ok",
                timestamp="2026-12-07T10:00:02.000Z",
                turn_index=0,
                provenance=ref,
            ),
            CompactionEvent(summary_text="Summary", auto=False, timestamp="2026-12-07T10:00:03.000Z", turn_index=0, provenance=ref),
            StateSwitchEvent(switch_type="model", previous_value="m-a", new_value="m-b", timestamp="2026-12-07T10:00:04.000Z", turn_index=1, provenance=ref),
            UserMessageEvent(text="Step 2", timestamp="2026-12-07T10:00:04.000Z", turn_index=1, provenance=ref),
            AssistantMessageEvent(text="On B.", model="m-b", timestamp="2026-12-07T10:00:05.000Z", turn_index=1, provenance=ref),
            StateSwitchEvent(switch_type="model", previous_value="m-b", new_value="m-a", timestamp="2026-12-07T10:00:06.000Z", turn_index=2, provenance=ref),
            UserMessageEvent(text="Step 3", timestamp="2026-12-07T10:00:06.000Z", turn_index=2, provenance=ref),
            AssistantMessageEvent(text="Back on A.", model="m-a", timestamp="2026-12-07T10:00:07.000Z", turn_index=2, provenance=ref),
            StateSwitchEvent(switch_type="model", previous_value="m-a", new_value="m-b", timestamp="2026-12-07T10:00:08.000Z", turn_index=3, provenance=ref),
            UserMessageEvent(text="Step 4", timestamp="2026-12-07T10:00:08.000Z", turn_index=3, provenance=ref),
            AssistantMessageEvent(text="Back on B.", model="m-b", timestamp="2026-12-07T10:00:09.000Z", turn_index=3, provenance=ref),
        ),
        raw_record_count=13,
    )
    journal = FileTransactionJournal(tmp_path / "archives")
    origin = OriginStamp(
        source_harness="codex",
        source_session_id="src-c13",
        source_path="/workspace/src.jsonl",
        transferred_at="2026-12-07T10:05:00.000Z",
    )
    written = claude.write_session(tricky, origin, TransferOptions(target_harness="claude"), journal)
    journal.commit()

    raw_recs = [json.loads(line) for line in Path(written.primary_path).read_text(encoding="utf-8").splitlines() if line.strip()]
    # Shared message.id across consecutive assistant text and tool_use.
    asst_text_rec = next(r for r in raw_recs if r.get("type") == "assistant" and r["message"]["content"][0]["type"] == "text")
    asst_tool_rec = next(r for r in raw_recs if r.get("type") == "assistant" and r["message"]["content"][0]["type"] == "tool_use")
    assert asst_text_rec["message"]["id"] == asst_tool_rec["message"]["id"]
    # Sanitized call_id matches Anthropic regex.
    sanitized_id = asst_tool_rec["message"]["content"][0]["id"]
    assert re.match(r"^[A-Za-z0-9_-]{1,64}$", sanitized_id)
    # compact_boundary sets parentUuid=None with logicalParentUuid pointing to previous record.
    cb = next(r for r in raw_recs if r.get("subtype") == "compact_boundary")
    assert cb["parentUuid"] is None
    assert isinstance(cb["logicalParentUuid"], str) and cb["logicalParentUuid"]

    re_read = claude.read_session(written.primary_path)
    assert verify_round_trip(tricky, re_read, "claude").verified is True
    switches = [ev.new_value for ev in re_read.events if isinstance(ev, StateSwitchEvent)]
    assert switches == ["m-b", "m-a", "m-b"]

    # H9: Post-transfer resume (new turn after transferred_at) carries forward newly added local memories!
    new_mem = claude_home / "projects" / "-workspace-demo" / "memory" / "post_resume.md"
    new_mem.write_text('---\ntype: "feedback"\nname: "Post Resume Note"\n---\nRemember this after resume.\n', encoding="utf-8")
    last_uuid = raw_recs[-1]["uuid"]
    raw_recs.append(
        {
            "type": "user",
            "uuid": "post-u1",
            "parentUuid": last_uuid,
            "sessionId": written.target_session_id,
            "cwd": "/workspace/demo",
            "timestamp": "2026-12-07T10:10:00.000Z",
            "message": {"role": "user", "content": "Continue work"},
        }
    )
    Path(written.primary_path).write_text("\n".join(json.dumps(r) for r in raw_recs) + "\n", encoding="utf-8")
    resumed = claude.read_session(written.primary_path)
    assert any(
        isinstance(ev, MemorySnapshotEvent) and ev.title == "Post Resume Note" and ev.category == "feedback"
        for ev in resumed.events
    )


def test_claude_nested_frontmatter_and_multihop_memory_sync_deduplication(tmp_path: Path) -> None:
    from rehitch.adapters.harnesses.claude.memory_io import read_claude_memories, sync_claude_memory_file
    from rehitch.domain.schemas.provenance import ProvenanceRef

    claude_home = tmp_path / "claude_polish"
    mem_dir = claude_home / "projects" / "-workspace-polish" / "memory"
    mem_dir.mkdir(parents=True)

    (mem_dir / "MEMORY.md").write_text("# Notes\n\n- Keep billing strict.\n", encoding="utf-8")
    (mem_dir / "billing.md").write_text(
        "---\nmetadata:\n  type: feedback\n  name: Billing Rules\n---\nNever skip tax validation.\n",
        encoding="utf-8",
    )
    loaded_mems = read_claude_memories(claude_home, "/workspace/polish", "ses-1")
    billing = next(m for m in loaded_mems if m.title == "Billing Rules")
    assert billing.category == "feedback"
    assert "Never skip tax validation." in billing.content

    journal = FileTransactionJournal(tmp_path / "archives")
    new_ki = MemorySnapshotEvent(
        scope="project",
        category="knowledge_item",
        title="Antigravity Finding",
        content="Use WAL-safe upsert on Windows.",
        source_path="/agy/knowledge/wal/metadata.json",
        provenance=ProvenanceRef(source_harness="antigravity", source_session_id="ag-9", record_index=0),
    )
    mem_path = sync_claude_memory_file(
        claude_home,
        "/workspace/polish",
        "antigravity",
        [*loaded_mems, new_ki],
        journal,
    )
    journal.commit()
    assert mem_path is not None
    synced_text = Path(mem_path).read_text(encoding="utf-8")
    assert "Antigravity Finding" in synced_text
    assert "### MEMORY.md" not in synced_text
    assert synced_text.count("Keep billing strict.") == 1


def test_claude_filters_local_command_wrappers_and_inherits_origin_model(tmp_path: Path) -> None:
    from rehitch.domain.schemas.events import UserMessageEvent
    from rehitch.domain.schemas.provenance import OriginStamp, ProvenanceRef
    from rehitch.domain.schemas.sessions import CanonicalSession

    claude_home = tmp_path / "claude_cmd"
    proj_dir = claude_home / "projects" / "-workspace-polish"
    proj_dir.mkdir(parents=True)

    ses_id = "22222222-3333-4444-8555-666666666666"
    jsonl_path = proj_dir / f"{ses_id}.jsonl"
    recs = [
        {
            "type": "user",
            "uuid": "u-cmd-0",
            "parentUuid": None,
            "sessionId": ses_id,
            "cwd": "/workspace/polish",
            "timestamp": "2026-12-15T10:00:00Z",
            "message": {"role": "user", "content": "<command-name>/compact</command-name>\n<command-message>compact</command-message>"},
        },
        {
            "type": "user",
            "uuid": "u-cmd-1",
            "parentUuid": "u-cmd-0",
            "sessionId": ses_id,
            "cwd": "/workspace/polish",
            "timestamp": "2026-12-15T10:00:01Z",
            "message": {"role": "user", "content": "<local-command-stdout>\x1b[32mCompacted\x1b[0m</local-command-stdout>"},
        },
        {
            "type": "user",
            "uuid": "u-real-1",
            "parentUuid": "u-cmd-1",
            "sessionId": ses_id,
            "cwd": "/workspace/polish",
            "timestamp": "2026-12-15T10:00:02Z",
            "message": {"role": "user", "content": "Explain why <command-name>/compact</command-name> appeared."},
        },
        {
            "type": "assistant",
            "uuid": "a-real-1",
            "parentUuid": "u-real-1",
            "sessionId": ses_id,
            "cwd": "/workspace/polish",
            "timestamp": "2026-12-15T10:00:03Z",
            "message": {"id": "m1", "role": "assistant", "model": "claude-sonnet-5-5", "content": [{"type": "text", "text": "It is a local CLI wrapper."}]},
        },
    ]
    jsonl_path.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    claude = ClaudeAdapter(claude_home=claude_home)
    listed = claude.list_sessions()
    assert listed[0].title == "Explain why <command-name>/compact</command-name> appeared."
    parsed = claude.read_session(str(jsonl_path))
    users = [ev for ev in parsed.events if isinstance(ev, UserMessageEvent)]
    assert len(users) == 1
    assert "Explain why" in users[0].text

    ref = ProvenanceRef(source_harness="antigravity", source_session_id="ag-ret", record_index=0)
    returning = CanonicalSession(
        session_id="ag-ret",
        source_harness="antigravity",
        source_path="/agy/ag-ret.db",
        source_sha256="c" * 64,
        cwd="/workspace/polish",
        primary_model=None,
        events=(
            UserMessageEvent(text="Turn 0", turn_index=0, provenance=ref),
            AssistantMessageEvent(text="Reply 0", model=None, turn_index=0, provenance=ref),
            StateSwitchEvent(switch_type="model", previous_value="claude-sonnet-5-5", new_value="claude-opus-5-5", turn_index=1, provenance=ref),
            UserMessageEvent(text="Turn 1", turn_index=1, provenance=ref),
            AssistantMessageEvent(text="Reply 1", model=None, turn_index=1, provenance=ref),
        ),
        raw_record_count=5,
    )
    ret_journal = FileTransactionJournal(tmp_path / "archives2")
    ret_written = claude.write_session(
        returning,
        OriginStamp(
            source_harness="antigravity",
            source_session_id="ag-ret",
            source_path="/agy/ag-ret.db",
            primary_model=None,
            cwd="/workspace/polish",
            transferred_at="2026-12-15T10:10:00Z",
            prior_hops=(
                OriginStamp(
                    source_harness="claude",
                    source_session_id="orig-c",
                    source_path="/c/orig.jsonl",
                    primary_model="claude-sonnet-5-5",
                    cwd="/workspace/polish",
                    transferred_at="2026-12-15T10:05:00Z",
                ),
            ),
        ),
        TransferOptions(target_harness="claude"),
        ret_journal,
    )
    ret_journal.commit()
    ret_recs = [json.loads(line) for line in Path(ret_written.primary_path).read_text(encoding="utf-8").splitlines() if line.strip()]
    asst_models = [r["message"]["model"] for r in ret_recs if r.get("type") == "assistant"]
    assert asst_models == ["claude-sonnet-5-5", "claude-opus-5-5"]


def test_claude_session_and_subagent_cut_off_mid_record_keep_their_complete_records(tmp_path: Path) -> None:
    from rehitch.domain.schemas.events import UserMessageEvent

    claude_home, _ = _copy_fixtures(tmp_path)
    project = claude_home / "projects" / "-workspace-demo"
    session_id = "11111111-1111-4111-8111-111111111111"
    transcript = project / f"{session_id}.jsonl"
    lines = transcript.read_bytes().splitlines(keepends=True)
    transcript.write_bytes(b"".join(lines[:7]) + lines[7][:200])
    subagent = project / session_id / "subagents" / "agent-sub01.jsonl"
    subagent.write_bytes(subagent.read_bytes().rstrip()[:-12])
    claude = ClaudeAdapter(claude_home=claude_home)

    assert [listed.session_id for listed in claude.list_sessions()] == [session_id]
    parsed = claude.read_session(session_id)

    assert parsed.raw_record_count == 7
    assert [ev.text for ev in parsed.events if isinstance(ev, UserMessageEvent)] == [
        "Review the lock ordering and plan tests.",
        "Now run tests with Opus.",
    ]
    assert [ev.text for ev in parsed.events if isinstance(ev, AssistantMessageEvent)] == [
        "Inspected lock order via subagent."
    ]
    (run,) = [ev for ev in parsed.events if isinstance(ev, SubagentRunEvent)]
    assert run.prompt == "Inspect auth subagent"
    assert [(step.tool_name, step.output_preview) for step in run.tool_steps] == [("Grep", "2 matches in auth.py")]
    assert "Auth locks verified" not in run.final_output


def _record(kind: str, uuid: str, parent: str | None, content: object, message_id: str | None = None) -> dict[str, object]:
    message: dict[str, object] = {"role": kind, "content": content}
    if message_id is not None:
        message |= {"id": message_id, "model": "claude-opus-5-5"}
    base = {"sessionId": "99999999-9999-4999-8999-999999999999", "cwd": "/shop", "timestamp": "2026-12-26T10:00:00.000Z"}
    return {**base, "type": kind, "uuid": uuid, "parentUuid": parent, "message": message}


def _use(call_id: str) -> list[dict[str, object]]:
    return [{"type": "tool_use", "id": call_id, "name": "Read", "input": {"file_path": f"/shop/{call_id}.txt"}}]


def _result(call_id: str) -> list[dict[str, object]]:
    return [{"type": "tool_result", "tool_use_id": call_id, "content": f"out {call_id}"}]


@pytest.mark.parametrize("continued_below", ["r1", "r2", "r3"])
def test_claude_keeps_every_tool_call_that_ran_beside_another(tmp_path: Path, continued_below: str) -> None:
    # Claude Code 2.1.358 hangs each result below its own call, and goes on below whichever came in last.
    records = [
        _record("user", "u1", None, "Read three files"),
        _record("assistant", "c1", "u1", _use("one"), "msg_1"),
        _record("assistant", "c2", "c1", _use("two"), "msg_1"),
        _record("assistant", "c3", "c2", _use("three"), "msg_1"),
        *(_record("user", f"r{n}", f"c{n}", _result(name)) for n, name in ((2, "two"), (1, "one"), (3, "three"))),
        _record("assistant", "x1", "u1", _use("abandoned"), "msg_0"),
        _record("user", "x2", "x1", _result("abandoned")),
        _record("assistant", "a1", continued_below, [{"type": "text", "text": "Done"}], "msg_2"),
    ]
    path = tmp_path / "projects" / "shop" / "99999999-9999-4999-8999-999999999999.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    events = ClaudeAdapter(claude_home=tmp_path).read_session(str(path)).events
    calls = {ev.call_id: (ev.output_text, ev.is_error) for ev in events if isinstance(ev, ToolExchangeEvent)}
    assert calls == {name: (f"out {name}", False) for name in ("one", "two", "three")}
    assert isinstance(events[-1], AssistantMessageEvent)


def test_claude_target_never_holds_a_failed_call_without_output(tmp_path: Path) -> None:
    records = [
        _record("user", "u1", None, "Read it"),
        _record("assistant", "c1", "u1", _use("one"), "msg_1"),
        _record("user", "r1", "c1", [{"type": "tool_result", "tool_use_id": "one", "content": "", "is_error": True}]),
        _record("assistant", "a1", "r1", [{"type": "text", "text": "Failed"}], "msg_2"),
    ]
    path = tmp_path / "projects" / "shop" / "99999999-9999-4999-8999-999999999999.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    adapters: dict[HarnessId, IHarnessAdapter] = {"claude": ClaudeAdapter(claude_home=tmp_path)}
    service = TransferService(adapters, RehitchConfig(), lambda: FileTransactionJournal(tmp_path / "archives"))
    written = service.transfer(str(path), "claude", TransferOptions(target_harness="claude")).target_path
    results = [
        block
        for line in Path(written).read_text(encoding="utf-8").splitlines()
        for block in json.loads(line).get("message", {}).get("content", [])
        if isinstance(block, dict) and block["type"] == "tool_result"
    ]
    assert [(block["content"], block["is_error"]) for block in results] == [("(no output)", True)]


def test_claude_names_a_document_after_the_file_the_assistant_read(tmp_path: Path) -> None:
    document = {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": "JVBERg=="}}
    records = [
        _record("user", "u1", None, "Read it"),
        _record("assistant", "c1", "u1", [{"type": "tool_use", "id": "one", "name": "Read", "input": {"file_path": "D:\\shop\\report.pdf"}}], "msg_1"),
        _record("user", "r1", "c1", [{"type": "tool_result", "tool_use_id": "one", "content": [document]}]),
        _record("assistant", "a1", "r1", [{"type": "text", "text": "Read"}], "msg_2"),
    ]
    path = tmp_path / "projects" / "shop" / "99999999-9999-4999-8999-999999999999.jsonl"
    path.parent.mkdir(parents=True)
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")
    call = next(ev for ev in ClaudeAdapter(claude_home=tmp_path).read_session(str(path)).events if isinstance(ev, ToolExchangeEvent))
    assert [file.filename for file in call.output_attachments] == ["report.pdf"]
