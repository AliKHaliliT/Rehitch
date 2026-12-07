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
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    UserMessageEvent,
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
