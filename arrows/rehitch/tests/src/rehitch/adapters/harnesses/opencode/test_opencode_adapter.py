import json
import shutil
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

from rehitch.adapters.filesystem import FileTransactionJournal
from rehitch.adapters.harnesses.claude import ClaudeAdapter
from rehitch.adapters.harnesses.opencode import IOpenCodeCliBridge, OpenCodeAdapter
from rehitch.core.config import RehitchConfig
from rehitch.domain.schemas.events import (
    CompactionEvent,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    ToolExchangeEvent,
)
from rehitch.domain.schemas.transfers import TransferOptions
from rehitch.services.transfer import TransferService

FIXTURES_ROOT = Path(__file__).resolve().parents[5] / "fixtures"


class _FakeOpenCodeBridge(IOpenCodeCliBridge):
    def __init__(self, version: str | None = "2.0.23") -> None:
        self._version = version
        self.stored: dict[str, str] = {}

    def detect_version(self) -> str | None:
        return self._version

    def import_bundle(self, bundle_path: Path) -> None:
        raw = bundle_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        sid = str(data["info"]["id"])
        self.stored[sid] = raw

    def export_bundle(self, session_id: str) -> str:
        return self.stored[session_id]


def test_opencode_reads_v2_and_legacy_sqlite_read_only_with_child_subagents(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "opencode.db"
    bundles_dir = tmp_path / "bundles"
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.executescript(
            """
            CREATE TABLE session_v2 (
                id TEXT PRIMARY KEY,
                parent_id TEXT,
                directory TEXT,
                title TEXT,
                time_created INTEGER,
                time_updated INTEGER,
                data TEXT
            );
            CREATE TABLE session_message (
                id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL,
                time_created INTEGER,
                data TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO session_v2 VALUES (?, NULL, ?, ?, 1796637600000, 1796637660000, ?)",
            (
                "ses_parent_v2",
                "/workspace/demo",
                "OpenCode SQLite Parent",
                json.dumps({"location": {"type": "directory", "path": "/workspace/demo"}}),
            ),
        )
        conn.execute(
            "INSERT INTO session_v2 VALUES (?, ?, ?, ?, 1796637610000, 1796637620000, ?)",
            (
                "ses_child_sub",
                "ses_parent_v2",
                "/workspace/demo",
                "Worker Scan",
                json.dumps({"location": {"type": "directory", "path": "/workspace/demo"}, "parentID": "ses_parent_v2"}),
            ),
        )
        conn.execute(
            "INSERT INTO session_message VALUES ('msg_1', 'ses_parent_v2', 1796637600000, ?)",
            (json.dumps({"id": "msg_1", "type": "user", "time": {"created": 1796637600000}, "text": "Inspect DB"}),),
        )
        conn.execute(
            "INSERT INTO session_message VALUES ('msg_2', 'ses_parent_v2', 1796637630000, ?)",
            (
                json.dumps(
                    {
                        "id": "msg_2",
                        "type": "assistant",
                        "time": {"created": 1796637630000},
                        "model": {"id": "opencode-sonnet-4", "providerID": "anthropic"},
                        "agent": "build",
                        "content": [{"type": "text", "text": "Inspection complete."}],
                    }
                ),
            ),
        )
        conn.execute(
            "INSERT INTO session_message VALUES ('msg_c1', 'ses_child_sub', 1796637610000, ?)",
            (json.dumps({"id": "msg_c1", "type": "user", "time": {"created": 1796637610000}, "text": "Scan files"}),),
        )
        conn.execute(
            "INSERT INTO session_message VALUES ('msg_c2', 'ses_child_sub', 1796637620000, ?)",
            (
                json.dumps(
                    {
                        "id": "msg_c2",
                        "type": "assistant",
                        "time": {"created": 1796637620000},
                        "model": {"id": "opencode-flash", "providerID": "google"},
                        "agent": "subagent",
                        "content": [{"type": "text", "text": "Zero issues found."}],
                    }
                ),
            ),
        )
        conn.commit()

    before_sha = sha256(db_path.read_bytes()).hexdigest()
    adapter = OpenCodeAdapter(
        opencode_db_path=db_path,
        bundles_dir=bundles_dir,
        cli_bridge=_FakeOpenCodeBridge(None),
    )
    listed = adapter.list_sessions()
    assert {d.session_id: d.is_subagent for d in listed} == {
        "ses_parent_v2": False,
        "ses_child_sub": True,
    }
    parsed = adapter.read_session(f"{db_path}#ses_parent_v2")
    assert any(isinstance(ev, SubagentRunEvent) and ev.subagent_id == "ses_child_sub" for ev in parsed.events)
    assert sha256(db_path.read_bytes()).hexdigest() == before_sha

    # Legacy 1.x SQLite database reading.
    legacy_db = tmp_path / "opencode_legacy.db"
    with closing(sqlite3.connect(str(legacy_db))) as conn:
        conn.executescript(
            """
            CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT, title TEXT, time_created INTEGER, time_updated INTEGER);
            CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, data TEXT NOT NULL);
            CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT NOT NULL, session_id TEXT NOT NULL, data TEXT NOT NULL);
            """
        )
        conn.execute("INSERT INTO session VALUES ('ses_legacy1', '/workspace/demo', 'Legacy v1', 1796637600000, 1796637610000)")
        conn.execute(
            "INSERT INTO message VALUES ('m1', 'ses_legacy1', ?)",
            (json.dumps({"id": "m1", "role": "user", "time": {"created": 1796637600000}}),),
        )
        conn.execute(
            "INSERT INTO part VALUES ('p1', 'm1', 'ses_legacy1', ?)",
            (json.dumps({"type": "text", "text": "Legacy question"}),),
        )
        conn.execute(
            "INSERT INTO message VALUES ('m2', 'ses_legacy1', ?)",
            (json.dumps({"id": "m2", "role": "assistant", "modelID": "claude-sonnet-4", "providerID": "anthropic", "time": {"created": 1796637610000}}),),
        )
        conn.execute(
            "INSERT INTO part VALUES ('p2', 'm2', 'ses_legacy1', ?)",
            (json.dumps({"type": "reasoning", "text": "Legacy thought"}),),
        )
        conn.execute(
            "INSERT INTO part VALUES ('p3', 'm2', 'ses_legacy1', ?)",
            (json.dumps({"type": "text", "text": "Legacy answer"}),),
        )
        conn.commit()
    legacy_adapter = OpenCodeAdapter(
        opencode_db_path=legacy_db,
        bundles_dir=bundles_dir,
        cli_bridge=_FakeOpenCodeBridge(None),
    )
    leg_session = legacy_adapter.read_session(f"{legacy_db}#ses_legacy1")
    assert leg_session.title == "Legacy v1"
    assert any(isinstance(ev, ReasoningSummaryEvent) and ev.summary_text == "Legacy thought" for ev in leg_session.events)


def test_opencode_bundle_round_trip_cli_and_offline_fallback(tmp_path: Path) -> None:
    claude_home = tmp_path / "claude_home"
    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    oc_dir = tmp_path / "opencode"
    shutil.copytree(FIXTURES_ROOT / "opencode", oc_dir)
    archives = tmp_path / "archives"

    claude = ClaudeAdapter(claude_home=claude_home)
    offline_oc = OpenCodeAdapter(
        opencode_db_path=tmp_path / "missing.db",
        bundles_dir=oc_dir / "bundles",
        cli_bridge=_FakeOpenCodeBridge(None),
    )
    fixture_parsed = offline_oc.read_session("ses_88888888888848888888888888888888")
    assert any(isinstance(ev, StateSwitchEvent) and ev.switch_type == "agent_mode" for ev in fixture_parsed.events)
    assert any(isinstance(ev, CompactionEvent) for ev in fixture_parsed.events)
    assert any(isinstance(ev, ToolExchangeEvent) and ev.tool_name == "opencode_shell" for ev in fixture_parsed.events)

    # Offline standalone mode (--output-bundle / no CLI).
    out_bundle = tmp_path / "exported.opencode.json"
    svc_offline = TransferService(
        adapters={"claude": claude, "opencode": offline_oc},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )
    res_off = svc_offline.transfer(
        "11111111-1111-4111-8111-111111111111",
        "claude",
        TransferOptions(target_harness="opencode", output_bundle_path=str(out_bundle)),
    )
    assert res_off.verification.verified is True
    assert "opencode session import --standalone" in res_off.resume_command
    assert "FAKE_OPENCODE_PROV_STATE" not in out_bundle.read_text(encoding="utf-8")

    # Active CLI bridge mode invokes import & export verification cleanly.
    fake_cli = _FakeOpenCodeBridge("2.0.23")
    online_oc = OpenCodeAdapter(
        opencode_db_path=tmp_path / "missing.db",
        bundles_dir=oc_dir / "bundles",
        cli_bridge=fake_cli,
    )
    svc_online = TransferService(
        adapters={"claude": claude, "opencode": online_oc},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )
    res_on = svc_online.transfer(
        "11111111-1111-4111-8111-111111111111",
        "claude",
        TransferOptions(target_harness="opencode"),
    )
    assert res_on.verification.verified is True
    assert res_on.target_session_id in fake_cli.stored
    assert res_on.resume_command == f"opencode -s {res_on.target_session_id}"
