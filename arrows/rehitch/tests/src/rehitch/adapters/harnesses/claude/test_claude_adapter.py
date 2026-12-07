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


def test_claude_sync_memory_bounds_long_entries(tmp_path: Path) -> None:
    claude_home, _ = _copy_fixtures(tmp_path)
    archives = tmp_path / "archives"
    claude = ClaudeAdapter(claude_home=claude_home)
    mem_path = claude_home / "projects" / "-workspace-demo" / "memory" / "MEMORY.md"
    mem_path.write_text("\n".join(f"Long line {i}" for i in range(250)), encoding="utf-8")

    service = TransferService(
        adapters={"claude": claude},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )
    outcome = service.transfer(
        "11111111-1111-4111-8111-111111111111",
        "claude",
        TransferOptions(target_harness="claude", sync_memories=True),
    )
    assert outcome.verification.verified is True
    assert len(mem_path.read_text(encoding="utf-8").splitlines()) <= 195
    assert len(mem_path.read_bytes()) <= 24_000
