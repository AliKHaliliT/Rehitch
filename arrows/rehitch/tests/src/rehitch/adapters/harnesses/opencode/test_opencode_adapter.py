import json
import shutil
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest

from rehitch.adapters.filesystem import FileTransactionJournal
from rehitch.adapters.harnesses.claude import ClaudeAdapter
from rehitch.adapters.harnesses.opencode import IOpenCodeCliBridge, OpenCodeAdapter
from rehitch.adapters.harnesses.opencode.adapter import _refuse_untested_version
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError, UnsupportedVersionError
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
    def __init__(self, version: str | None = "2.6.7") -> None:
        self._version = version
        self.stored: dict[str, str] = {}

    def detect_version(self) -> str | None:
        return self._version

    def import_bundle(self, bundle_path: Path, directory: str) -> None:
        raw = bundle_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        sid = str(data["info"]["id"])
        self.stored[sid] = raw

    def export_bundle(self, session_id: str) -> str:
        return self.stored[session_id]

    def delete_session(self, session_id: str) -> None:
        return None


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
    fake_cli = _FakeOpenCodeBridge("2.6.7")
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


def test_opencode_dual_tables_blob_and_locator_resolution(tmp_path: Path) -> None:
    from rehitch.adapters.harnesses.opencode.db_reader import _ro_sqlite_uri

    # C9: Read-only URI uses file:/// with forward slashes (never %5C).
    uri = _ro_sqlite_uri(tmp_path / "opencode.db")
    assert uri.startswith("file:///")
    assert uri.endswith("?mode=ro")
    assert "%5C" not in uri

    # C10 & H11: Upgraded OpenCode 2.0 DB having BOTH session_v2 AND legacy session + BLOB data + v1 subagent.
    dual_db = tmp_path / "dual_opencode.db"
    with closing(sqlite3.connect(str(dual_db))) as conn:
        conn.executescript(
            """
            CREATE TABLE session_v2 (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT, title TEXT, time_created INTEGER, time_updated INTEGER, data BLOB);
            CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, time_created INTEGER, data BLOB NOT NULL);
            CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT, title TEXT, time_created INTEGER, time_updated INTEGER);
            CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, data BLOB NOT NULL);
            CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT NOT NULL, session_id TEXT NOT NULL, data BLOB NOT NULL);
            """
        )
        conn.execute(
            "INSERT INTO session_v2 VALUES ('ses_v2_main', NULL, '/workspace/demo', 'V2 Session', 1796637600000, 1796637650000, ?)",
            (json.dumps({"location": {"type": "directory", "path": "/workspace/demo"}}).encode("utf-8"),),
        )
        conn.execute(
            "INSERT INTO session_message VALUES ('m_v2_1', 'ses_v2_main', 1796637600000, ?)",
            (json.dumps({"id": "m_v2_1", "type": "user", "time": {"created": 1796637600000}, "text": "Hello v2"}).encode("utf-8"),),
        )
        conn.execute(
            "INSERT INTO session_message VALUES ('m_v2_2', 'ses_v2_main', 1796637610000, ?)",
            (
                json.dumps(
                    {
                        "id": "m_v2_2",
                        "type": "assistant",
                        "time": {"created": 1796637610000},
                        "model": {"id": "opencode-sonnet", "providerID": "anthropic"},
                        "content": [{"type": "text", "text": "Reply v2"}],
                    }
                ).encode("utf-8"),
            ),
        )
        conn.execute(
            "INSERT INTO session VALUES ('ses_v1_main', NULL, '/workspace/demo', 'V1 Legacy Session', 1796637500000, 1796637550000)"
        )
        conn.execute(
            "INSERT INTO session VALUES ('ses_v1_child', 'ses_v1_main', '/workspace/demo', 'V1 Child', 1796637510000, 1796637520000)"
        )
        conn.execute(
            "INSERT INTO message VALUES ('m_v1_1', 'ses_v1_main', ?)",
            (json.dumps({"id": "m_v1_1", "role": "user", "time": {"created": 1796637500000}}).encode("utf-8"),),
        )
        conn.execute(
            "INSERT INTO part VALUES ('p_v1_1', 'm_v1_1', 'ses_v1_main', ?)",
            (json.dumps({"type": "text", "text": "Hello v1"}).encode("utf-8"),),
        )
        conn.execute(
            "INSERT INTO message VALUES ('m_v1_2', 'ses_v1_main', ?)",
            (json.dumps({"id": "m_v1_2", "role": "assistant", "time": {"created": 1796637520000}}).encode("utf-8"),),
        )
        conn.execute(
            "INSERT INTO part VALUES ('p_v1_2', 'm_v1_2', 'ses_v1_main', ?)",
            (json.dumps({"type": "text", "text": "Reply v1"}).encode("utf-8"),),
        )
        conn.execute(
            "INSERT INTO message VALUES ('m_c1', 'ses_v1_child', ?)",
            (json.dumps({"id": "m_c1", "role": "user", "time": {"created": 1796637510000}}).encode("utf-8"),),
        )
        conn.execute(
            "INSERT INTO part VALUES ('p_c1', 'm_c1', 'ses_v1_child', ?)",
            (json.dumps({"type": "text", "text": "Child prompt"}).encode("utf-8"),),
        )
        conn.execute(
            "INSERT INTO message VALUES ('m_c2', 'ses_v1_child', ?)",
            (json.dumps({"id": "m_c2", "role": "assistant", "time": {"created": 1796637515000}}).encode("utf-8"),),
        )
        conn.execute(
            "INSERT INTO part VALUES ('p_c2', 'm_c2', 'ses_v1_child', ?)",
            (json.dumps({"type": "text", "text": "Child output"}).encode("utf-8"),),
        )
        conn.commit()

    oc_adapter = OpenCodeAdapter(
        opencode_db_path=dual_db,
        bundles_dir=tmp_path / "bundles",
        cli_bridge=_FakeOpenCodeBridge(None),
    )
    listed_ids = {d.session_id for d in oc_adapter.list_sessions()}
    assert {"ses_v2_main", "ses_v1_main", "ses_v1_child"} <= listed_ids
    v1_parsed = oc_adapter.read_session(f"{dual_db}#ses_v1_main")
    assert any(isinstance(ev, SubagentRunEvent) and ev.subagent_id == "ses_v1_child" for ev in v1_parsed.events)

    # C2: Bare DB path is NOT owned; db#ses_... locator IS owned and resolves through TransferService.
    assert not oc_adapter.owns_path(str(dual_db))
    assert oc_adapter.owns_path(f"{dual_db}#ses_v2_main")

    # H11: Pretty-printed bundle with >600 bytes before "messages" still passes owns_path.
    pretty_bundle = tmp_path / "pretty.opencode.json"
    pretty_bundle.write_text(
        json.dumps(
            {
                "info": {
                    "id": "ses_pretty",
                    "title": "P" * 700,
                    "location": {"type": "directory", "path": "/workspace/demo"},
                    "time": {"created": 1796637600000, "updated": 1796637600000},
                },
                "messages": [],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    assert oc_adapter.owns_path(str(pretty_bundle))

    claude_home = tmp_path / "claude_home"
    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    claude = ClaudeAdapter(claude_home=claude_home)
    svc = TransferService(
        adapters={"claude": claude, "opencode": oc_adapter},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives"),
    )
    # C2: Transfer directly from opencode.db#ses_v2_main locator.
    from_locator = svc.transfer(f"{dual_db}#ses_v2_main", "opencode", TransferOptions(target_harness="claude"))
    assert from_locator.verification.verified is True


def test_opencode_cli_version_gate_rollback_delete_and_no_primary_model(tmp_path: Path) -> None:
    import pytest

    from rehitch.domain.exceptions import UnsupportedVersionError, VerificationFailedError
    from rehitch.domain.schemas.events import AssistantMessageEvent, UserMessageEvent
    from rehitch.domain.schemas.provenance import OriginStamp, ProvenanceRef
    from rehitch.domain.schemas.sessions import CanonicalSession
    from rehitch.services.transfer.transfer_service import verify_round_trip

    claude_home = tmp_path / "claude_home"
    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    claude = ClaudeAdapter(claude_home=claude_home)
    missing_db = tmp_path / "missing.db"

    # C11: OpenCode 1.x CLI raises UnsupportedVersionError unless allow_untested_cli=True.
    old_cli = _FakeOpenCodeBridge("1.9.4")
    old_oc = OpenCodeAdapter(opencode_db_path=missing_db, bundles_dir=tmp_path / "bundles2", cli_bridge=old_cli)
    svc_old = TransferService(
        adapters={"claude": claude, "opencode": old_oc},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives2"),
    )
    with pytest.raises(UnsupportedVersionError):
        svc_old.transfer("11111111-1111-4111-8111-111111111111", "claude", TransferOptions(target_harness="opencode"))

    # C11: Failed verification triggers rollback delete_session cleanup on CLI bridge.
    class _CorruptExportBridge(_FakeOpenCodeBridge):
        def __init__(self) -> None:
            super().__init__("2.6.7")
            self.deleted: list[str] = []

        def export_bundle(self, session_id: str) -> str:
            raw = json.loads(self.stored[session_id])
            raw["messages"] = raw["messages"][:1]
            return json.dumps(raw)

        def delete_session(self, session_id: str) -> None:
            self.deleted.append(session_id)
            self.stored.pop(session_id, None)

    corrupt_bridge = _CorruptExportBridge()
    rollback_oc = OpenCodeAdapter(opencode_db_path=missing_db, bundles_dir=tmp_path / "bundles3", cli_bridge=corrupt_bridge)
    svc_rb = TransferService(
        adapters={"claude": claude, "opencode": rollback_oc},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives3"),
    )
    with pytest.raises(VerificationFailedError):
        svc_rb.transfer("11111111-1111-4111-8111-111111111111", "claude", TransferOptions(target_harness="opencode"))
    assert len(corrupt_bridge.deleted) == 1
    assert corrupt_bridge.stored == {}

    # C16: Session with primary_model=None and an assistant model does NOT fail verification with phantom StateSwitchEvent.
    ref = ProvenanceRef(source_harness="antigravity", source_session_id="no-prim", record_index=0)
    no_primary = CanonicalSession(
        session_id="no-prim",
        source_harness="antigravity",
        source_path="/workspace/no-prim.db",
        source_sha256="a" * 64,
        cwd="/workspace/demo",
        primary_model=None,
        events=(
            UserMessageEvent(text="Turn 0", turn_index=0, provenance=ref),
            AssistantMessageEvent(text="Reply 0", model=None, turn_index=0, provenance=ref),
            UserMessageEvent(text="Turn 1", turn_index=1, provenance=ref),
            AssistantMessageEvent(text="Reply 1", model="gemini-3.1-pro", turn_index=1, provenance=ref),
        ),
        raw_record_count=4,
    )
    oc_adapter = OpenCodeAdapter(
        opencode_db_path=missing_db,
        bundles_dir=tmp_path / "bundles4",
        cli_bridge=_FakeOpenCodeBridge(None),
    )
    journal = FileTransactionJournal(tmp_path / "archives4")
    origin = OriginStamp(
        source_harness="antigravity",
        source_session_id="no-prim",
        source_path="/workspace/no-prim.db",
        transferred_at="2026-12-07T00:00:00.000Z",
    )
    written = oc_adapter.write_session(no_primary, origin, TransferOptions(target_harness="opencode"), journal)
    re_read = oc_adapter.read_session(written.primary_path)
    report = verify_round_trip(no_primary, re_read, "opencode")
    assert report.verified is True
    journal.commit()


@pytest.mark.parametrize(
    ("version", "accepted"),
    [("opencode v2.1.0", True), ("2.6.7", True), ("2.0.32", False), ("2.7.0", False), ("1.2.6", False), ("12.6.1", False)],
)
def test_opencode_versions_whose_schema_the_output_passes_are_accepted(version: str, accepted: bool) -> None:
    if accepted:
        _refuse_untested_version(version, allow_untested_cli=False)
    else:
        with pytest.raises(UnsupportedVersionError, match="through 2.6.x"):
            _refuse_untested_version(version, allow_untested_cli=False)


def test_opencode_shared_db_bounds_per_session_not_whole_database(tmp_path: Path) -> None:
    import pytest

    from rehitch.domain.exceptions import CorruptSessionError

    db_path = tmp_path / "large_shared_opencode.db"
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.executescript(
            """
            CREATE TABLE session_v2 (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT, title TEXT, time_created INTEGER, time_updated INTEGER, data TEXT);
            CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, time_created INTEGER, data TEXT NOT NULL);
            CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT, title TEXT, time_created INTEGER, time_updated INTEGER);
            CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, data TEXT NOT NULL);
            CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT NOT NULL, session_id TEXT NOT NULL, data TEXT NOT NULL);
            """
        )
        for idx in range(6):
            sid = f"ses_bulky_{idx}"
            conn.execute(
                "INSERT INTO session_v2 VALUES (?, NULL, '/workspace/demo', ?, 1796637600000, 1796637610000, ?)",
                (sid, f"Bulky {idx}", json.dumps({"location": {"type": "directory", "path": "/workspace/demo"}})),
            )
            conn.execute(
                "INSERT INTO session_message VALUES (?, ?, 1796637600000, ?)",
                (f"m_bulk_{idx}", sid, json.dumps({"id": f"m_bulk_{idx}", "type": "user", "text": "X" * 12_000})),
            )
        conn.execute(
            "INSERT INTO session_v2 VALUES ('ses_small_ok', NULL, '/workspace/demo', 'Small OK', 1796637620000, 1796637630000, ?)",
            (json.dumps({"location": {"type": "directory", "path": "/workspace/demo"}}),),
        )
        conn.execute(
            "INSERT INTO session_message VALUES ('m_small_1', 'ses_small_ok', 1796637620000, ?)",
            (json.dumps({"id": "m_small_1", "type": "user", "text": "Tiny session"}),),
        )
        conn.execute(
            "INSERT INTO session VALUES ('ses_v1_small', '/workspace/demo', 'V1 Small', 1796637600000, 1796637610000)"
        )
        conn.execute(
            "INSERT INTO message VALUES ('mv1_1', 'ses_v1_small', ?)",
            (json.dumps({"id": "mv1_1", "role": "user", "time": {"created": 1796637600000}}),),
        )
        conn.execute(
            "INSERT INTO part VALUES ('pv1_1', 'mv1_1', 'ses_v1_small', ?)",
            (json.dumps({"type": "text", "text": "Small legacy"}),),
        )
        conn.execute(
            "INSERT INTO session VALUES ('ses_v1_huge', '/workspace/demo', 'V1 Huge', 1796637600000, 1796637610000)"
        )
        conn.execute(
            "INSERT INTO message VALUES ('mv1_h', 'ses_v1_huge', ?)",
            (json.dumps({"id": "mv1_h", "role": "user", "time": {"created": 1796637600000}}),),
        )
        conn.execute(
            "INSERT INTO part VALUES ('pv1_h', 'mv1_h', 'ses_v1_huge', ?)",
            (json.dumps({"type": "text", "text": "Y" * 12_000}),),
        )
        conn.commit()

    # Entire shared DB (~90 KB) is much larger than max_source_bytes (10_000).
    assert db_path.stat().st_size > 10_000
    adapter = OpenCodeAdapter(
        opencode_db_path=db_path,
        bundles_dir=tmp_path / "bundles_cap",
        config=RehitchConfig(max_source_bytes=10_000),
        cli_bridge=_FakeOpenCodeBridge(None),
    )
    listed = {d.session_id for d in adapter.list_sessions()}
    assert {"ses_small_ok", "ses_v1_small", "ses_bulky_0"} <= listed

    small = adapter.read_session(f"{db_path}#ses_small_ok")
    assert small.title == "Small OK"
    small_v1 = adapter.read_session(f"{db_path}#ses_v1_small")
    assert small_v1.title == "V1 Small"

    with pytest.raises(CorruptSessionError):
        adapter.read_session(f"{db_path}#ses_bulky_0")
    with pytest.raises(CorruptSessionError):
        adapter.read_session(f"{db_path}#ses_v1_huge")


class _ImportTimesOutBridge(_FakeOpenCodeBridge):
    def import_bundle(self, bundle_path: Path, directory: str) -> None:
        super().import_bundle(bundle_path, directory)
        raise CorruptSessionError("opencode session import failed to execute: timed out")

    def delete_session(self, session_id: str) -> None:
        self.stored.pop(session_id, None)


def test_opencode_import_that_fails_after_storing_the_session_leaves_nothing_behind(tmp_path: Path) -> None:
    claude_home = tmp_path / "claude_home"
    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    bundles_dir = tmp_path / "bundles"
    bridge = _ImportTimesOutBridge()
    opencode = OpenCodeAdapter(opencode_db_path=tmp_path / "missing.db", bundles_dir=bundles_dir, cli_bridge=bridge)
    service = TransferService(
        adapters={"claude": ClaudeAdapter(claude_home=claude_home), "opencode": opencode},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives"),
    )

    with pytest.raises(CorruptSessionError, match="timed out"):
        service.transfer("11111111-1111-4111-8111-111111111111", "claude", TransferOptions(target_harness="opencode"))

    assert bridge.stored == {}
    assert list(bundles_dir.iterdir()) == []


@pytest.mark.parametrize("value", [1e300, 10**400, 1e18])
def test_opencode_time_that_no_calendar_has_is_left_out(value: float) -> None:
    from rehitch.adapters.harnesses.opencode.timestamps import epoch_ms_to_iso

    assert epoch_ms_to_iso(value) is None
    assert epoch_ms_to_iso(1_796_637_600_000) == "2026-12-07T10:00:00.000Z"
