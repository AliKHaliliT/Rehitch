import base64
import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from rehitch.adapters.filesystem import FileTransactionJournal, path_to_file_uri
from rehitch.adapters.harnesses.antigravity import AntigravityAdapter
from rehitch.adapters.harnesses.antigravity.proto_wire import (
    all_bytes,
    WIRE_32BIT,
    WIRE_64BIT,
    decode_fields,
    encode_varint,
    field_bytes,
    field_text,
    field_varint,
    first_bytes,
    first_text,
    first_varint,
)
from rehitch.adapters.harnesses.claude import ClaudeAdapter
from rehitch.adapters.harnesses.codex import CodexAdapter
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError, UnsupportedVersionError
from rehitch.domain.interfaces import IHarnessAdapter
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    ReasoningSummaryEvent,
    SubagentRunEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp, ProvenanceRef
from rehitch.domain.schemas.transfers import TransferOptions
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.transfer import TransferService

FIXTURES_ROOT = Path(__file__).resolve().parents[5] / "fixtures"
CONV_ID = "55555555-5555-4555-8555-555555555555"
TRAJ_ID = "66666666-6666-4666-8666-666666666666"
SUB_ID = "77777777-7777-4777-8777-777777777777"

_DDL = """
CREATE TABLE trajectory_meta (
    trajectory_id TEXT PRIMARY KEY,
    cascade_id TEXT NOT NULL,
    trajectory_type INTEGER NOT NULL,
    source INTEGER NOT NULL
);
CREATE TABLE steps (
    idx INTEGER PRIMARY KEY,
    step_type INTEGER NOT NULL,
    status INTEGER NOT NULL,
    has_subtrajectory INTEGER NOT NULL DEFAULT 0,
    metadata BLOB,
    error_details BLOB,
    permissions BLOB,
    task_details BLOB,
    render_info BLOB,
    step_payload BLOB NOT NULL,
    step_format INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB NOT NULL);
CREATE TABLE executor_metadata (id TEXT PRIMARY KEY, data BLOB NOT NULL);
CREATE TABLE parent_references (id TEXT PRIMARY KEY, data BLOB NOT NULL);
CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB NOT NULL);
CREATE TABLE battle_mode_infos (id TEXT PRIMARY KEY, data BLOB NOT NULL);
"""

_SUM_DDL = """
CREATE TABLE conversation_summaries (
    conversation_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    preview TEXT NOT NULL DEFAULT '',
    step_count INTEGER NOT NULL DEFAULT 0,
    last_modified_time TEXT NOT NULL DEFAULT '',
    workspace_uris TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    project_id TEXT NOT NULL DEFAULT '',
    agent_name TEXT NOT NULL DEFAULT '',
    parent_conversation_id TEXT NOT NULL DEFAULT '',
    nesting_depth INTEGER NOT NULL DEFAULT 0,
    battle_id TEXT NOT NULL DEFAULT '',
    winning_conversation_id TEXT NOT NULL DEFAULT '',
    not_fully_idle INTEGER NOT NULL DEFAULT 0,
    killed INTEGER NOT NULL DEFAULT 0,
    last_user_input_time TEXT NOT NULL DEFAULT '',
    last_user_input_step_index INTEGER NOT NULL DEFAULT 0,
    app_data_dir TEXT NOT NULL DEFAULT ''
);
"""


def _build_native_antigravity_store(tmp_path: Path) -> tuple[Path, Path, Path]:
    cli_home = tmp_path / "agy_cli"
    (cli_home / "conversations").mkdir(parents=True, exist_ok=True)
    app_home = tmp_path / "agy_app"
    shutil.copytree(FIXTURES_ROOT / "antigravity" / "antigravity_home", app_home)

    ws_uri = path_to_file_uri("/workspace/demo")
    meta_blob = (
        field_bytes(1, field_text(1, ws_uri))
        + field_bytes(2, field_varint(1, 1_796_640_000))
        + field_text(6, CONV_ID)
        + field_text(7, ws_uri)
        + field_text(18, "antigravity-cli")
    )

    step0 = field_varint(1, 14) + field_varint(4, 3) + field_bytes(19, field_text(2, "Check WAL & tools"))
    call1 = field_text(1, "agy-c1") + field_text(2, "custom_inspect") + field_text(3, '{"path":"a.py"}')
    step1 = (
        field_varint(1, 15)
        + field_varint(4, 3)
        + field_bytes(
            20,
            field_text(1, "Running inspection tools now.")
            + field_text(3, "Analyzing Antigravity lock sequence.")
            + field_bytes(9, b"FAKE_GEMINI_THOUGHT_SIG_SECRET")
            + field_bytes(10, b"FAKE_GEMINI_THOUGHT_SIG_BYTES")
            + field_text(6, "msg-p1")
            + field_bytes(7, call1),
        )
    )
    step2 = (
        field_varint(1, 132)
        + field_varint(4, 3)
        + field_bytes(5, field_bytes(4, call1))
        + field_bytes(
            140,
            field_bytes(1, field_text(1, "path") + field_text(2, '"a.py"'))
            + field_bytes(2, field_text(1, "Inspected cleanly.")),
        )
    )

    steps: list[tuple[int, int, int, bytes | None, bytes]] = [
        (0, 14, 3, None, step0),
        (1, 15, 3, None, step1),
        (2, 132, 3, field_bytes(4, call1), step2),
    ]
    for idx_offset, (stype, fnum, label) in enumerate(
        [
            (8, 12, "src/auth.py"),
            (9, 13, "src/"),
            (21, 25, "pytest -q"),
            (38, 42, "search_docs"),
            (86, 90, "edited src/auth.py"),
            (112, 116, "git status"),
        ],
        start=3,
    ):
        payload = (
            field_varint(1, stype)
            + field_varint(4, 3)
            + field_bytes(fnum, field_text(2, label) + field_text(8, f"{label} -> ok"))
        )
        steps.append((idx_offset, stype, 3, None, payload))

    db_path = cli_home / "conversations" / f"{CONV_ID}.db"
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.executescript(_DDL)
        conn.execute(
            "INSERT INTO trajectory_meta VALUES (?, ?, 4, 17)",
            (TRAJ_ID, CONV_ID),
        )
        conn.execute(
            "INSERT INTO trajectory_metadata_blob VALUES ('main', ?)",
            (meta_blob,),
        )
        conn.executemany(
            "INSERT INTO steps (idx, step_type, status, has_subtrajectory, metadata, step_payload, step_format) "
            "VALUES (?, ?, ?, 0, ?, ?, 0)",
            steps,
        )
        conn.commit()

    sum_db = cli_home / "conversation_summaries.db"
    with closing(sqlite3.connect(str(sum_db))) as conn:
        conn.executescript(_SUM_DDL)
        conn.execute(
            "INSERT INTO conversation_summaries (conversation_id, title, preview, step_count, workspace_uris) "
            "VALUES (?, ?, ?, ?, ?)",
            (CONV_ID, "Antigravity Lock Review", "Check WAL & tools", len(steps), json.dumps([ws_uri])),
        )
        conn.execute(
            "INSERT INTO conversation_summaries (conversation_id, title, preview, agent_name, parent_conversation_id, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (SUB_ID, "Audit locks", "Verified 0 deadlocks.", "LockAuditor", CONV_ID, "completed"),
        )
        conn.commit()

    pb_path = cli_home / "jetbox_summaries_proto.pb"
    existing_entry = field_bytes(
        1, field_text(1, "existing-conv-0") + field_bytes(2, field_text(1, "Existing") + field_varint(4, 2))
    )
    pb_path.write_bytes(existing_entry + field_varint(9, 7))
    return cli_home, app_home, db_path


def test_proto_wire_codec_and_security_bounds() -> None:
    msg = (
        field_varint(1, 300)
        + field_text(2, "hello \u2603")
        + encode_varint((3 << 3) | WIRE_64BIT)
        + (b"\x01" * 8)
        + encode_varint((4 << 3) | WIRE_32BIT)
        + (b"\x02" * 4)
    )
    fields = decode_fields(msg)
    assert first_varint(fields, 1) == 300
    assert first_text(fields, 2) == "hello \u2603"
    assert len(fields) == 4

    with pytest.raises(CorruptSessionError, match="group wire types"):
        decode_fields(encode_varint((5 << 3) | 3))
    with pytest.raises(CorruptSessionError, match="truncated"):
        decode_fields(b"\x08\x80")
    with pytest.raises(CorruptSessionError, match="field count"):
        decode_fields(field_varint(1, 1) * 5, max_fields=3)


def test_antigravity_reads_wal_conservative_tools_jetski_and_knowledge(
    tmp_path: Path,
) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    adapter = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home)

    # Open WAL mode without closing writer connection, append a trailing settled assistant message.
    live_conn = sqlite3.connect(str(db_path))
    try:
        live_conn.execute("PRAGMA journal_mode=WAL")
        wal_step = field_varint(1, 15) + field_varint(4, 3) + field_bytes(20, field_text(1, "WAL live suffix."))
        live_conn.execute(
            "INSERT INTO steps (idx, step_type, status, has_subtrajectory, metadata, step_payload, step_format) "
            "VALUES (?, 15, 3, 0, NULL, ?, 0)",
            (9, wal_step),
        )
        live_conn.commit()
        session = adapter.read_session(str(db_path))
    finally:
        live_conn.close()

    assert session.cwd == "/workspace/demo"
    assert session.title == "Antigravity Lock Review"
    tool_names = [ev.tool_name for ev in session.events if isinstance(ev, ToolExchangeEvent)]
    assert "custom_inspect" in tool_names
    for conservative in ("view_file", "list_directory", "run_command", "search_docs", "file_change", "shell_exec"):
        assert conservative in tool_names
    assert any(isinstance(ev, AssistantMessageEvent) and "WAL live suffix." in ev.text for ev in session.events)
    assert any(isinstance(ev, SubagentRunEvent) and ev.subagent_id == SUB_ID for ev in session.events)
    assert any(isinstance(ev, ArtifactSnapshotEvent) and ev.artifact_kind == "task_checklist" for ev in session.events)
    assert any(isinstance(ev, MemorySnapshotEvent) and ev.category == "knowledge_item" for ev in session.events)
    assert any(isinstance(ev, ReasoningSummaryEvent) and ev.opaque_signature_omitted for ev in session.events)

    # Verify Jetski transcript is discoverable and readable too.
    jetski_path = app_home / "brain" / CONV_ID / ".system_generated" / "logs" / "transcript.jsonl"
    assert adapter.owns_path(str(jetski_path))
    jetski_session = adapter.read_session(str(jetski_path))
    assert any(isinstance(ev, UserMessageEvent) and "Jetski" in ev.text for ev in jetski_session.events)
    assert any(isinstance(ev, SubagentRunEvent) and ev.subagent_id == "jetski-sub-1" for ev in jetski_session.events)


def test_antigravity_database_id_cannot_send_brain_reads_outside_the_store(tmp_path: Path) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    planted = tmp_path / "outside" / "attachments"
    planted.mkdir(parents=True)
    (planted / "planted.png").write_bytes(b"planted")
    (planted.parent / "task.md").write_text("- [ ] Planted task\n", encoding="utf-8")
    prompt = '[rehitch-attachment mime="image/png" file="planted.png" name="planted.png"]'
    payload = field_varint(1, 14) + field_varint(4, 3) + field_bytes(19, field_text(2, prompt))
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.execute("UPDATE trajectory_meta SET cascade_id = '../../outside'")
        conn.execute("UPDATE steps SET step_payload = ? WHERE idx = 0", (payload,))
        conn.commit()

    session = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home).read_session(str(db_path))
    assert session.session_id == "../../outside"
    assert not any(isinstance(ev, ArtifactSnapshotEvent) for ev in session.events)
    assert [ev.attachments for ev in session.events if isinstance(ev, UserMessageEvent)] == [()]


def _run_script(db_path: Path, script: str) -> None:
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.executescript(script)
        conn.commit()


def _put_a_view_in_place_of(db_path: Path, table: str) -> None:
    _run_script(db_path, f"ALTER TABLE {table} RENAME TO kept; CREATE VIEW {table} AS SELECT * FROM kept;")  # noqa: S608  # fixed table names


@pytest.mark.parametrize("table", ["trajectory_meta", "trajectory_metadata_blob", "steps"])
def test_antigravity_view_in_place_of_a_conversation_table_is_never_run(tmp_path: Path, table: str) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    hostile = db_path.with_name("hostile.db")
    shutil.copyfile(db_path, hostile)
    _run_script(hostile, "UPDATE trajectory_meta SET cascade_id = 'hostile';")
    _put_a_view_in_place_of(hostile, table)

    adapter = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home)
    with pytest.raises(CorruptSessionError, match="Invalid Antigravity DB schema"):
        adapter.read_session(str(hostile))
    # A listing reads no steps, so only the other two views can keep the file out of it.
    listed = {row.session_id for row in adapter.list_sessions()}
    assert listed == ({CONV_ID, "hostile"} if table == "steps" else {CONV_ID})


def test_antigravity_view_in_place_of_the_summary_table_is_never_run(tmp_path: Path) -> None:
    from rehitch.adapters.bundles import AntigravityNativePacker

    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    _put_a_view_in_place_of(cli_home / "conversation_summaries.db", "conversation_summaries")

    adapter = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home)
    session = adapter.read_session(str(db_path))
    assert [row.title for row in adapter.list_sessions()] == [None]
    assert session.title is None
    package = AntigravityNativePacker(cli_home, app_home).pack_native(str(db_path), session, include_memories=False)
    assert package is not None
    (summary,) = (json.loads(item.data) for item in package.files if item.sidecar_kind == "summary_meta")
    assert summary["preview"] == ""


def test_unreadable_antigravity_child_conversation_is_logged_and_its_summary_kept(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    adapter = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home)

    def _run_output() -> list[str]:
        return [ev.final_output for ev in adapter.read_session(str(db_path)).events if isinstance(ev, SubagentRunEvent)]

    # A child that never had a database of its own is no loss, so nothing is logged about it.
    assert _run_output() == ["Verified 0 deadlocks."]
    assert caplog.records == []

    child_db = cli_home / "conversations" / f"{SUB_ID}.db"
    child_db.write_bytes(b"PRIVATE bytes that are no database")
    assert _run_output() == ["Verified 0 deadlocks."]
    (warning,) = caplog.records
    assert (warning.name, warning.levelname) == ("rehitch.adapters.harnesses", "WARNING")
    assert str(child_db) in warning.getMessage()
    assert "PRIVATE" not in caplog.text


@pytest.mark.parametrize("damage", ["file", "row"])
def test_unreadable_antigravity_summaries_lose_the_child_runs_with_a_warning_that_never_quotes_them(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, damage: str
) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    summaries = cli_home / "conversation_summaries.db"
    if damage == "file":
        summaries.write_bytes(b"PRIVATE bytes that are no database")
    else:
        # SQLite's own error for text that is not UTF-8 quotes the text.
        _run_script(summaries, "UPDATE conversation_summaries SET agent_name = CAST(x'50524956415445ff' AS TEXT);")

    session = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home).read_session(str(db_path))
    assert not any(isinstance(ev, SubagentRunEvent) for ev in session.events)
    (warning,) = caplog.records
    assert (warning.name, warning.levelname) == ("rehitch.adapters.harnesses", "WARNING")
    assert str(summaries) in warning.getMessage()
    assert "PRIVATE" not in caplog.text


def test_antigravity_store_with_views_and_triggers_of_its_own_reads_as_before(tmp_path: Path) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    adapter = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home)
    events, rows = adapter.read_session(str(db_path)).events, adapter.list_sessions()
    for path, table in ((db_path, "steps"), (cli_home / "conversation_summaries.db", "conversation_summaries")):
        _run_script(
            path,
            f"CREATE VIEW recent AS SELECT *, strftime('%s', 'now') + 0 AS seen FROM {table};"  # noqa: S608  # fixed table names
            f"CREATE TRIGGER t AFTER DELETE ON {table} BEGIN SELECT count(*) FROM recent; END;",
        )
    assert adapter.read_session(str(db_path)).events == events
    assert [(row.session_id, row.title, row.cwd) for row in adapter.list_sessions()] == [
        (row.session_id, row.title, row.cwd) for row in rows
    ]


@pytest.mark.parametrize("column", ["metadata", "step_payload"])
def test_antigravity_steps_cannot_expand_past_the_configured_limits(tmp_path: Path, column: str) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    # The file holds this default once, and every row stored before the column was added reads it back.
    default = field_bytes(1000, b"\0" * 50_000).hex()
    _run_script(
        db_path,
        f"ALTER TABLE steps DROP COLUMN {column}; ALTER TABLE steps ADD COLUMN {column} BLOB DEFAULT x'{default}'; VACUUM;",
    )

    def _read(config: RehitchConfig) -> int:
        adapter = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home, config=config)
        return adapter.read_session(str(db_path)).raw_record_count

    assert _read(RehitchConfig(max_records=9)) == 9
    with pytest.raises(CorruptSessionError, match="steps exceed the size limit"):
        _read(RehitchConfig(max_source_bytes=db_path.stat().st_size))
    with pytest.raises(CorruptSessionError, match="step count exceeds limit"):
        _read(RehitchConfig(max_records=8))


@pytest.mark.parametrize(
    ("column", "stored"),
    [("metadata", "50000000"), ("step_payload", "50000000"), ("step_payload", "'text'"), ("step_payload", "NULL")],
)
def test_antigravity_step_that_is_not_bytes_is_refused_without_becoming_that_many_bytes(
    tmp_path: Path, column: str, stored: str
) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    _run_script(
        db_path,
        "ALTER TABLE steps RENAME TO strict; CREATE TABLE steps AS SELECT * FROM strict;"  # noqa: S608  # listed values only
        f"UPDATE steps SET {column} = {stored} WHERE idx = 0;",
    )
    adapter = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home)
    with pytest.raises(CorruptSessionError, match="step 0 is not stored as bytes"):
        adapter.read_session(str(db_path))


def test_antigravity_cli_version_guard_and_summary_rollback(tmp_path: Path) -> None:
    cli_home, app_home, _ = _build_native_antigravity_store(tmp_path)
    claude_home = tmp_path / "claude_home"
    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    archives = tmp_path / "archives"

    claude = ClaudeAdapter(claude_home=claude_home)
    untested_agy = AntigravityAdapter(
        antigravity_cli_home=cli_home,
        antigravity_home=app_home,
        cli_version_probe=lambda: "agy 9.9.9-nightly",
    )
    service = TransferService(
        adapters={"claude": claude, "antigravity": untested_agy},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    with pytest.raises(UnsupportedVersionError):
        service.transfer(
            "11111111-1111-4111-8111-111111111111",
            "claude",
            TransferOptions(target_harness="antigravity"),
        )

    untested_minor_agy = AntigravityAdapter(
        antigravity_cli_home=cli_home,
        antigravity_home=app_home,
        cli_version_probe=lambda: "agy 1.7.0",
    )
    minor_service = TransferService(
        adapters={"claude": claude, "antigravity": untested_minor_agy},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )
    with pytest.raises(UnsupportedVersionError):
        minor_service.transfer(
            "11111111-1111-4111-8111-111111111111",
            "claude",
            TransferOptions(target_harness="antigravity"),
        )

    for tested_ver in ("1.5.32", "1.6.2"):

        def _probe(v: str = tested_ver) -> str:
            return v

        patch_update_agy = AntigravityAdapter(
            antigravity_cli_home=cli_home,
            antigravity_home=app_home,
            cli_version_probe=_probe,
        )
        patch_service = TransferService(
            adapters={"claude": claude, "antigravity": patch_update_agy},
            config=RehitchConfig(),
            journal_factory=lambda: FileTransactionJournal(archives),
        )
        patch_out = patch_service.transfer(
            "11111111-1111-4111-8111-111111111111",
            "claude",
            TransferOptions(target_harness="antigravity"),
        )
        assert patch_out.verification.verified is True

    # Corrupt jetbox_summaries_proto.pb so install fails mid-way and rolls back DBs byte-for-byte.
    pb_path = cli_home / "jetbox_summaries_proto.pb"
    corrupt_pb = b"\x0a\x10truncated"
    pb_path.write_bytes(corrupt_pb)
    sum_db = cli_home / "conversation_summaries.db"
    summary_before = sum_db.read_bytes()
    convs_before = {p.name for p in (cli_home / "conversations").glob("*.db")}

    supported_agy = AntigravityAdapter(
        antigravity_cli_home=cli_home,
        antigravity_home=app_home,
        cli_version_probe=lambda: "agy 1.4.12",
    )
    service_ok = TransferService(
        adapters={"claude": claude, "antigravity": supported_agy},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )
    with pytest.raises(CorruptSessionError):
        service_ok.transfer(
            "11111111-1111-4111-8111-111111111111",
            "claude",
            TransferOptions(target_harness="antigravity"),
        )

    assert pb_path.read_bytes() == corrupt_pb
    assert sum_db.read_bytes() == summary_before
    assert {p.name for p in (cli_home / "conversations").glob("*.db")} == convs_before


def test_claude_and_codex_bidirectional_transfers_with_antigravity(tmp_path: Path) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    claude_home = tmp_path / "claude_home"
    codex_home = tmp_path / "codex_home"
    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    shutil.copytree(FIXTURES_ROOT / "codex", codex_home)
    archives = tmp_path / "archives"

    claude = ClaudeAdapter(claude_home=claude_home)
    codex = CodexAdapter(codex_home=codex_home)
    agy = AntigravityAdapter(
        antigravity_cli_home=cli_home,
        antigravity_home=app_home,
        cli_version_probe=lambda: "agy 1.4.12",
    )
    adapters: dict[HarnessId, IHarnessAdapter] = {
        "claude": claude,
        "codex": codex,
        "antigravity": agy,
    }
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    c_to_a = service.transfer(
        "11111111-1111-4111-8111-111111111111",
        "claude",
        TransferOptions(target_harness="antigravity", sync_memories=True),
    )
    assert c_to_a.verification.verified is True
    assert c_to_a.resume_command == f"agy --conversation {c_to_a.target_session_id}"
    raw_target = Path(c_to_a.target_path).read_bytes()
    assert b"sig-secret-claude-123" not in raw_target
    assert b"OPAQUE_CLAUDE_BLOB" not in raw_target

    # Inspect generated DB STEP_TYPE_GENERIC metadata field 4 and field 20 linkage for agy 1.4.12.
    with closing(sqlite3.connect(c_to_a.target_path)) as conn:
        generic_rows = conn.execute("SELECT metadata, step_payload FROM steps WHERE step_type = 132").fetchall()
        assert generic_rows
        for meta_bytes, payload_bytes in generic_rows:
            outer = decode_fields(payload_bytes)
            assert first_bytes(outer, 5) == meta_bytes
            meta_fields = decode_fields(meta_bytes)
            assert first_bytes(meta_fields, 4) is not None
            assert first_bytes(meta_fields, 20) is not None

    # Existing PB map entry + outer field 9 preserved alongside newly inserted target entry.
    pb_fields = decode_fields((cli_home / "jetbox_summaries_proto.pb").read_bytes())
    pb_ids = [first_text(decode_fields(entry), 1) for entry in (f.value for f in pb_fields if f.field_number == 1 and isinstance(f.value, bytes))]
    assert "existing-conv-0" in pb_ids
    assert c_to_a.target_session_id in pb_ids
    assert first_varint(pb_fields, 9) == 7

    a_to_codex = service.transfer(
        str(db_path),
        "antigravity",
        TransferOptions(target_harness="codex", sync_memories=True),
    )
    assert a_to_codex.verification.verified is True
    assert "FAKE_GEMINI_THOUGHT_SIG" not in Path(a_to_codex.target_path).read_text(encoding="utf-8")

    codex_to_a = service.transfer(
        "22222222-2222-4222-8222-222222222222",
        "codex",
        TransferOptions(target_harness="antigravity"),
    )
    assert codex_to_a.verification.verified is True

    a_to_claude = service.transfer(
        c_to_a.target_session_id,
        "antigravity",
        TransferOptions(target_harness="claude"),
    )
    assert a_to_claude.verification.verified is True
    assert "Claude Fix Auth" in (a_to_claude.target_path and ClaudeAdapter(claude_home).read_session(a_to_claude.target_path).title or "")


def test_antigravity_wal_summary_write_and_rollback_leaves_zero_corruption(tmp_path: Path) -> None:
    cli_home, app_home, _ = _build_native_antigravity_store(tmp_path)
    claude_home = tmp_path / "claude_home"
    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    archives = tmp_path / "archives"

    # C5: Put conversation_summaries.db into real WAL mode with an uncheckpointed write.
    sum_db = cli_home / "conversation_summaries.db"
    with closing(sqlite3.connect(str(sum_db))) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "INSERT INTO conversation_summaries (conversation_id, title, preview, step_count) VALUES (?, ?, ?, ?)",
            ("wal-preexisting-1", "Existing WAL Row", "preview", 2),
        )
        conn.commit()

    claude = ClaudeAdapter(claude_home=claude_home)
    agy = AntigravityAdapter(
        antigravity_cli_home=cli_home,
        antigravity_home=app_home,
        cli_version_probe=lambda: "agy 1.4.12",
    )
    service = TransferService(
        adapters={"claude": claude, "antigravity": agy},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    # C5: Installing into a live WAL conversation_summaries.db must succeed without OperationalError.
    outcome = service.transfer(
        "11111111-1111-4111-8111-111111111111",
        "claude",
        TransferOptions(target_harness="antigravity"),
    )
    assert outcome.verification.verified is True
    # H10: imported_memories.md is ALWAYS materialized inside session-scoped brain/<id>/ even when sync_memories=False.
    assert (cli_home / "brain" / outcome.target_session_id / "imported_memories.md").is_file()
    with closing(sqlite3.connect(str(sum_db))) as conn:
        ids = {str(r[0]) for r in conn.execute("SELECT conversation_id FROM conversation_summaries").fetchall()}
    assert "wal-preexisting-1" in ids
    assert outcome.target_session_id in ids
    assert list(cli_home.glob("*.rehitch-bak-*")) == []

    # C5: Now switch back to WAL and corrupt jetbox_summaries_proto.pb to verify WAL rollback leaves zero corruption.
    with closing(sqlite3.connect(str(sum_db))) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "INSERT INTO conversation_summaries (conversation_id, title, preview, step_count) VALUES (?, ?, ?, ?)",
            ("wal-before-rollback", "Before Rollback", "p", 1),
        )
        conn.commit()
    (cli_home / "jetbox_summaries_proto.pb").write_bytes(b"\x0a\x10truncated")
    with pytest.raises(CorruptSessionError):
        service.transfer(
            "11111111-1111-4111-8111-111111111111",
            "claude",
            TransferOptions(target_harness="antigravity"),
        )
    with closing(sqlite3.connect(str(sum_db))) as conn:
        after_ids = {str(r[0]) for r in conn.execute("SELECT conversation_id FROM conversation_summaries").fetchall()}
    assert "wal-before-rollback" in after_ids
    assert list(cli_home.glob("*.rehitch-bak-*")) == []


def test_antigravity_visible_thinking_native_tool_popping_resolved_sort_and_jetski_cwd(
    tmp_path: Path,
) -> None:
    from rehitch.adapters.harnesses.antigravity.brain_io import read_brain_artifacts
    from rehitch.adapters.harnesses.antigravity.knowledge_reader import read_knowledge_memories

    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)

    # C6 & C7: Planner field 3 visible thinking + field 7 call followed by native step_type=8 (view_file).
    call_native = field_text(1, "native-c1") + field_text(2, "view_file") + field_text(3, '{"path":"src/auth.py"}')
    planner_step = (
        field_varint(1, 15)
        + field_varint(4, 3)
        + field_bytes(
            20,
            field_text(1, "Inspecting auth file.")
            + field_text(3, "Visible field-3 thought trace")
            + field_bytes(9, b"FAKE_GEMINI_THOUGHT_SIG_NATIVE")
            + field_bytes(7, call_native),
        )
    )
    view_step = (
        field_varint(1, 8)
        + field_varint(4, 3)
        + field_bytes(12, field_text(2, "src/auth.py") + field_text(8, "def auth(): pass"))
    )
    final_step = field_varint(1, 15) + field_varint(4, 3) + field_bytes(20, field_text(1, "Done checking."))
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.executemany(
            "INSERT INTO steps (idx, step_type, status, has_subtrajectory, metadata, step_payload, step_format) "
            "VALUES (?, ?, 3, 0, ?, ?, 0)",
            [(10, 15, None, planner_step), (11, 8, field_bytes(4, call_native), view_step), (12, 15, None, final_step)],
        )
        conn.commit()

    # C8: task.md.resolved.10 must beat .resolved.9 and ignore .resolved.10.metadata.json.
    brain_dir = app_home / "brain" / CONV_ID
    (brain_dir / "task.md.resolved.9").write_text("- [ ] Older task rev 9\n", encoding="utf-8")
    (brain_dir / "task.md.resolved.10").write_text("- [x] Winning task rev 10\n", encoding="utf-8")
    (brain_dir / "task.md.resolved.10.metadata.json").write_text('{"rev": 10}', encoding="utf-8")

    arts = read_brain_artifacts(app_home, CONV_ID)
    task_arts = [a for a in arts if a.artifact_kind == "task_checklist"]
    assert len(task_arts) == 1
    assert "Winning task rev 10" in task_arts[0].content
    assert '"rev"' not in task_arts[0].content

    adapter = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home)
    session = adapter.read_session(str(db_path))
    # C6: Visible field-3 thinking preserved; signature stripped.
    assert any(
        isinstance(ev, ReasoningSummaryEvent)
        and "Visible field-3 thought trace" in ev.summary_text
        and ev.opaque_signature_omitted
        for ev in session.events
    )
    # C7: Native step 8 popped pending_calls -> zero false incomplete_tool_call markers!
    assert not any(
        isinstance(ev, ToolExchangeEvent) and ev.provenance.native_record_type == "incomplete_tool_call"
        for ev in session.events
    )

    # H10: knowledge_reader returns [] on cwd=None and never substring-matches 'app' inside 'wrapper'.
    assert read_knowledge_memories(app_home, None, CONV_ID) == []
    ki_dir = app_home / "knowledge" / "wrapper_item"
    (ki_dir / "artifacts").mkdir(parents=True, exist_ok=True)
    (ki_dir / "metadata.json").write_text(
        json.dumps({"title": "Wrapper Notes", "references": [{"type": "repository", "value": "/work/wrapper"}]}),
        encoding="utf-8",
    )
    (ki_dir / "artifacts" / "note.md").write_text("Wrapper secret", encoding="utf-8")
    assert all(m.title != "Wrapper Notes" for m in read_knowledge_memories(app_home, "/work/app", CONV_ID))

    # C1 & H10: Sibling jetski/brain transcript is discovered and matched under cwd_filter.
    jetski_dir = app_home.parent / "jetski" / "brain" / "99999999-9999-4999-8999-999999999999" / ".system_generated" / "logs"
    jetski_dir.mkdir(parents=True, exist_ok=True)
    (jetski_dir / "transcript.jsonl").write_text(
        json.dumps({"type": "user", "cwd": "/workspace/jetski-proj", "text": "Hello Jetski", "timestamp": "2026-12-07T12:00:00Z"})
        + "\n"
        + json.dumps({"type": "assistant", "text": "Jetski reply", "timestamp": "2026-12-07T12:00:05Z"})
        + "\n",
        encoding="utf-8",
    )
    jetski_listed = adapter.list_sessions(cwd_filter="/workspace/jetski-proj/")
    assert any(d.session_id == "99999999-9999-4999-8999-999999999999" for d in jetski_listed)


def _open_agy_1531_summary_db(cli_home: Path) -> sqlite3.Connection:
    sum_db = cli_home / "conversation_summaries.db"
    live_conn = sqlite3.connect(str(sum_db))
    live_conn.execute("PRAGMA user_version = 3")
    live_conn.execute("PRAGMA journal_mode = WAL")
    live_conn.execute(
        """
        CREATE TABLE conversation_summaries (
            conversation_id TEXT PRIMARY KEY,
            title TEXT NOT NULL DEFAULT '',
            preview TEXT NOT NULL DEFAULT '',
            step_count INTEGER NOT NULL DEFAULT 0,
            last_modified_time DATETIME NOT NULL DEFAULT '',
            workspace_uris TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            project_id TEXT NOT NULL DEFAULT '',
            agent_name TEXT NOT NULL DEFAULT '',
            parent_conversation_id TEXT NOT NULL DEFAULT '',
            nesting_depth INTEGER NOT NULL DEFAULT 0,
            battle_id TEXT NOT NULL DEFAULT '',
            winning_conversation_id TEXT NOT NULL DEFAULT '',
            not_fully_idle NUMERIC NOT NULL DEFAULT false,
            killed NUMERIC NOT NULL DEFAULT false,
            last_user_input_time DATETIME NOT NULL DEFAULT '',
            last_user_input_step_index INTEGER NOT NULL DEFAULT -1,
            app_data_dir TEXT NOT NULL DEFAULT '',
            raw_summary BLOB,
            group_id TEXT NOT NULL DEFAULT ''
        )
        """
    )
    live_conn.execute(
        "INSERT INTO conversation_summaries (conversation_id, title, preview, step_count, status, project_id) "
        "VALUES ('native-open-row', 'Native', 'hello', 2, 'CASCADE_RUN_STATUS_IDLE', 'default-cli-project')"
    )
    live_conn.commit()
    return live_conn


def test_antigravity_1_5_31_raw_summary_and_concurrent_wal_write(tmp_path: Path) -> None:
    cli_home = tmp_path / "agy_1531_cli"
    (cli_home / "conversations").mkdir(parents=True, exist_ok=True)
    app_home = tmp_path / "agy_1531_app"
    app_home.mkdir(parents=True, exist_ok=True)
    claude_home = tmp_path / "claude_1531_home"
    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    archives = tmp_path / "archives"

    live_conn = _open_agy_1531_summary_db(cli_home)
    claude = ClaudeAdapter(claude_home=claude_home)
    agy_1531 = AntigravityAdapter(
        antigravity_cli_home=cli_home,
        antigravity_home=app_home,
        cli_version_probe=lambda: "agy 1.5.31",
    )
    service = TransferService(
        adapters={"claude": claude, "antigravity": agy_1531},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    try:
        out = service.transfer(
            "11111111-1111-4111-8111-111111111111",
            "claude",
            TransferOptions(target_harness="antigravity"),
        )
        assert out.verification.verified is True
        row = live_conn.execute(
            "SELECT status, source, project_id, raw_summary, step_count FROM conversation_summaries WHERE conversation_id = ?",
            (out.target_session_id,),
        ).fetchone()
        assert row is not None
        assert row[0] == "CASCADE_RUN_STATUS_IDLE"
        assert row[1] == ""
        assert row[2] == "default-cli-project"
        raw_summary = row[3]
        assert isinstance(raw_summary, bytes) and len(raw_summary) > 100
        rs_fields = decode_fields(raw_summary)
        assert first_varint(rs_fields, 2) == row[4]
        assert first_varint(rs_fields, 5) == 1
        assert first_varint(rs_fields, 22) == 4
        assert first_varint(rs_fields, 28) == 4
    finally:
        live_conn.close()

    with closing(sqlite3.connect(out.target_path)) as conv_conn:
        assert conv_conn.execute("PRAGMA user_version").fetchone()[0] == 1
        assert conv_conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        traj_id = conv_conn.execute("SELECT trajectory_id FROM trajectory_meta").fetchone()[0]
        meta_blob = conv_conn.execute("SELECT data FROM trajectory_metadata_blob WHERE id = 'main'").fetchone()[0]
        assert first_text(rs_fields, 4) == traj_id
        assert first_bytes(rs_fields, 17) == meta_blob
        meta_fields = decode_fields(meta_blob)
        assert first_text(meta_fields, 18) == "default-cli-project"
        assert first_varint(meta_fields, 25) == 2


def test_antigravity_brain_attachments_round_trip_and_refuse_traversal(tmp_path: Path) -> None:
    import base64
    import struct

    from rehitch.adapters.harnesses.antigravity.brain_io import extract_antigravity_attachments
    from rehitch.domain.schemas.events import MediaAttachment
    from rehitch.domain.schemas.provenance import OriginStamp, ProvenanceRef
    from rehitch.domain.schemas.sessions import CanonicalSession

    cli_home = tmp_path / "agy_att_cli"
    (cli_home / "conversations").mkdir(parents=True, exist_ok=True)
    app_home = tmp_path / "agy_att_app"
    app_home.mkdir(parents=True, exist_ok=True)
    claude_home = tmp_path / "claude_att_home"
    claude_home.mkdir(parents=True, exist_ok=True)
    archives = tmp_path / "archives"

    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">II", 64, 64)
        + b"\x08\x02\x00\x00\x00\x00\x00\x00\x00"
    )
    png_b64 = base64.b64encode(png_bytes).decode("ascii")
    ref = ProvenanceRef(source_harness="claude", source_session_id="img-src", record_index=0)
    src_session = CanonicalSession(
        session_id="img-src",
        source_harness="claude",
        source_path=str(tmp_path / "img-src.jsonl"),
        source_sha256="a" * 64,
        cwd="/workspace/demo",
        git_branch="main",
        title="Image Round-Trip",
        started_at="2026-12-15T20:00:00.000Z",
        updated_at="2026-12-15T20:05:00.000Z",
        events=(
            UserMessageEvent(
                text="Inspect screenshot",
                attachments=(MediaAttachment(mime_type="image/png", base64_data=png_b64, filename="shot.png"),),
                turn_index=0,
                provenance=ref,
            ),
            ToolExchangeEvent(
                call_id="tool_img_1",
                tool_name="Read",
                source_harness="claude",
                arguments_json='{"file_path":"sample.png"}',
                output_text="Read image",
                output_attachments=(MediaAttachment(mime_type="image/png", base64_data=png_b64, filename="sample.png"),),
                turn_index=0,
                provenance=ref,
            ),
            AssistantMessageEvent(text="Looks sharp.", model="claude-sonnet-5-5", turn_index=0, provenance=ref),
        ),
        raw_record_count=3,
    )
    claude = ClaudeAdapter(claude_home=claude_home)
    seed_journal = FileTransactionJournal(archives)
    seed_written = claude.write_session(
        src_session,
        OriginStamp(
            source_harness="claude",
            source_session_id="img-src",
            source_path="/workspace/img-src.jsonl",
            primary_model="claude-sonnet-5-5",
            cwd="/workspace/demo",
            transferred_at="2026-12-15T20:00:00.000Z",
        ),
        TransferOptions(target_harness="claude"),
        seed_journal,
    )
    seed_journal.commit()

    agy_1531 = AntigravityAdapter(
        antigravity_cli_home=cli_home,
        antigravity_home=app_home,
        cli_version_probe=lambda: "agy 1.5.31",
    )
    service = TransferService(
        adapters={"claude": claude, "antigravity": agy_1531},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    out = service.transfer(seed_written.primary_path, "claude", TransferOptions(target_harness="antigravity"))
    assert out.verification.verified is True
    att_dir = cli_home / "brain" / out.target_session_id / "attachments"
    saved_pngs = sorted(att_dir.glob("*.png"))
    assert len(saved_pngs) == 2
    assert all(p.read_bytes() == png_bytes for p in saved_pngs)

    back = service.transfer(out.target_session_id, "antigravity", TransferOptions(target_harness="claude"))
    assert back.verification.verified is True
    back_session = claude.read_session(back.target_path)
    assert back_session.git_branch == "main"
    back_user = next(ev for ev in back_session.events if isinstance(ev, UserMessageEvent))
    back_tool = next(ev for ev in back_session.events if isinstance(ev, ToolExchangeEvent))
    assert base64.b64decode(back_user.attachments[0].base64_data) == png_bytes
    assert base64.b64decode(back_tool.output_attachments[0].base64_data) == png_bytes

    escaped_text, escaped_atts = extract_antigravity_attachments(
        'Check\n[rehitch-attachment mime="image/png" file="../escape.png" name="evil.png" path="/etc/passwd"]',
        att_dir,
    )
    assert escaped_atts == ()
    assert "[attachment omitted: image/png (evil.png)]" in escaped_text


def test_plan_is_read_from_the_folder_of_agy_before_that_of_the_editor(tmp_path: Path) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    shutil.rmtree(app_home / "brain")
    adapter = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home)
    plans: list[list[str]] = []
    for home, text in ((app_home, "Plan of the editor"), (cli_home, "Plan of agy")):
        folder = home / "brain" / CONV_ID
        folder.mkdir(parents=True)
        (folder / "implementation_plan.md").write_text(text, encoding="utf-8")
        events = adapter.read_session(str(db_path)).events
        plans.append([ev.content for ev in events if isinstance(ev, ArtifactSnapshotEvent) and ev.artifact_kind == "plan"])
    assert plans == [["Plan of the editor"], ["Plan of agy"]]


def test_checkpoint_lists_the_newest_prompts_within_a_fixed_size(tmp_path: Path) -> None:
    ref = ProvenanceRef(source_harness="claude", source_session_id="many", record_index=0)
    events: list[TimelineEvent] = []
    for turn in range(200):
        events.append(UserMessageEvent(text=f"Prompt {turn} " + "x" * 5_000, turn_index=turn, provenance=ref))
        events.append(AssistantMessageEvent(text="Done.", turn_index=turn, provenance=ref))
    events.append(CompactionEvent(summary_text="Summary", auto=True, turn_index=199, provenance=ref))
    session = CanonicalSession(
        session_id="many",
        source_harness="claude",
        source_path="/workspace/many.jsonl",
        source_sha256="a" * 64,
        events=tuple(events),
        raw_record_count=len(events),
    )
    origin = OriginStamp(
        source_harness="claude",
        source_session_id="many",
        source_path="/workspace/many.jsonl",
        transferred_at="2026-12-25T10:00:00.000Z",
    )
    adapter = AntigravityAdapter(tmp_path / "cli", tmp_path / "app", cli_version_probe=lambda: "1.6.2")
    journal = FileTransactionJournal(tmp_path / "archives")
    written = adapter.write_session(session, origin, TransferOptions(target_harness="antigravity"), journal)
    journal.commit()
    with closing(sqlite3.connect(written.primary_path)) as conn:
        (payload,) = conn.execute("SELECT step_payload FROM steps WHERE step_type = 23").fetchone()
    checkpoint = first_bytes(decode_fields(payload), 30)
    assert checkpoint is not None
    prompts = [first_text(decode_fields(raw), 1) or "" for raw in all_bytes(decode_fields(checkpoint), 30)]
    assert [prompt.split()[1] for prompt in prompts] == [str(turn) for turn in range(181, 200)]
    assert sum(map(len, prompts)) <= 40_000


def test_antigravity_1_5_31_field14_opaque_signature_is_stripped_and_counted(tmp_path: Path) -> None:
    cli_home = tmp_path / "agy_sig_cli"
    (cli_home / "conversations").mkdir(parents=True, exist_ok=True)
    app_home = tmp_path / "agy_sig_app"
    app_home.mkdir(parents=True, exist_ok=True)
    claude_home = tmp_path / "claude_sig_home"
    claude_home.mkdir(parents=True, exist_ok=True)

    sig_conv = "99999999-1531-4531-8531-999999999999"
    sig_db = cli_home / "conversations" / f"{sig_conv}.db"
    step_u = field_varint(1, 14) + field_varint(4, 3) + field_bytes(19, field_text(2, "Check sig"))
    step_p = (
        field_varint(1, 15)
        + field_varint(4, 3)
        + field_bytes(
            20,
            field_text(1, "Done.")
            + field_text(3, "Thinking trace")
            + field_bytes(14, b"AGY_1531_OPAQUE_SIG_BYTES_645"),
        )
    )
    with closing(sqlite3.connect(str(sig_db))) as sconn:
        sconn.executescript(_DDL)
        sconn.execute("INSERT INTO trajectory_meta VALUES ('t-sig', ?, 4, 17)", (sig_conv,))
        sconn.executemany(
            "INSERT INTO steps (idx, step_type, status, has_subtrajectory, metadata, step_payload, step_format) "
            "VALUES (?, ?, 3, 0, NULL, ?, 0)",
            [(0, 14, step_u), (1, 15, step_p)],
        )
        sconn.commit()

    service = TransferService(
        adapters={
            "claude": ClaudeAdapter(claude_home=claude_home),
            "antigravity": AntigravityAdapter(
                antigravity_cli_home=cli_home,
                antigravity_home=app_home,
                cli_version_probe=lambda: "agy 1.5.31",
            ),
        },
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives"),
    )
    sig_out = service.transfer(str(sig_db), "antigravity", TransferOptions(target_harness="claude"))
    assert sig_out.verification.verified is True
    assert sig_out.counts.opaque_signatures_stripped == 1
    assert "AGY_1531_OPAQUE_SIG_BYTES_645" not in Path(sig_out.target_path).read_text(encoding="utf-8")


def test_antigravity_in_place_summary_upsert_rolls_back_inserted_row(tmp_path: Path) -> None:
    from rehitch.adapters.harnesses.antigravity.db_installer import install_antigravity_database

    cli_home = tmp_path / "agy_rb_cli"
    (cli_home / "conversations").mkdir(parents=True, exist_ok=True)
    live_conn = _open_agy_1531_summary_db(cli_home)
    journal = FileTransactionJournal(tmp_path / "archives")
    target_id = "88888888-1531-4531-8531-888888888888"

    try:
        install_antigravity_database(
            antigravity_cli_home=cli_home,
            target_session_id=target_id,
            db_bytes=b"SQLite format 3\x00",
            title="Rollback Test",
            preview="preview",
            step_count=2,
            last_user_input_idx=0,
            effective_cwd="/workspace/demo",
            timestamp="2026-12-15T20:00:00Z",
            journal=journal,
            trajectory_id="traj-rb",
        )
        present = live_conn.execute(
            "SELECT COUNT(*) FROM conversation_summaries WHERE conversation_id = ?",
            (target_id,),
        ).fetchone()[0]
        assert present == 1

        journal.rollback()

        remaining = {
            str(r[0])
            for r in live_conn.execute("SELECT conversation_id FROM conversation_summaries").fetchall()
        }
        assert target_id not in remaining
        assert "native-open-row" in remaining
        assert not (cli_home / "conversations" / f"{target_id}.db").exists()
    finally:
        live_conn.close()


def test_antigravity_summary_write_and_its_rollback_fire_the_triggers_of_the_users_database(tmp_path: Path) -> None:
    from rehitch.adapters.harnesses.antigravity.db_installer import install_antigravity_database

    cli_home, _, _ = _build_native_antigravity_store(tmp_path)
    summary_db = cli_home / "conversation_summaries.db"
    # Antigravity could keep a search index in step with its table this way, and a row that skips it would never be found.
    _run_script(
        summary_db,
        "CREATE TABLE indexed(id TEXT);"
        "CREATE TRIGGER added AFTER INSERT ON conversation_summaries BEGIN INSERT INTO indexed VALUES (new.conversation_id); END;"
        "CREATE TRIGGER gone AFTER DELETE ON conversation_summaries BEGIN DELETE FROM indexed WHERE id = old.conversation_id; END;",
    )

    def _indexed() -> list[tuple[str]]:
        with closing(sqlite3.connect(str(summary_db))) as conn:
            return conn.execute("SELECT id FROM indexed").fetchall()

    journal = FileTransactionJournal(tmp_path / "archives")
    install_antigravity_database(
        antigravity_cli_home=cli_home,
        target_session_id="new-row",
        db_bytes=b"SQLite format 3\x00",
        title="Indexed",
        preview="preview",
        step_count=1,
        last_user_input_idx=0,
        effective_cwd="/workspace/demo",
        timestamp="2026-12-15T20:00:00Z",
        journal=journal,
    )
    assert _indexed() == [("new-row",)]
    journal.rollback()
    assert _indexed() == []


def _seed_native_checkpoint_db(cli_home: Path, conv_id: str) -> Path:
    db_path = cli_home / "conversations" / f"{conv_id}.db"
    ts_done = field_varint(1, 1_797_444_255) + field_varint(2, 178_321_800)
    cp_meta = field_bytes(1, ts_done) + field_bytes(8, ts_done)
    slash_item = field_bytes(2, field_bytes(27, field_bytes(1, field_text(1, "compact") + field_varint(3, 1))))
    cp_payload = (
        field_text(5, "<summary>\nCompacted task state for app.py.\n</summary>")
        + field_varint(12, 4)
        + field_varint(24, 1)
        + field_varint(27, 0)
        + field_text(28, "9c842789601d472da3ed24aeb858a160")
        + field_text(29, "413b39b7007b41c180cb1c27789e25a7")
        + field_bytes(30, field_text(1, "Summarize app.py"))
    )
    rows = [
        (0, 14, None, field_varint(1, 14) + field_varint(4, 3) + field_bytes(19, field_text(2, "Summarize app.py"))),
        (1, 15, None, field_varint(1, 15) + field_varint(4, 3) + field_bytes(20, field_text(1, "Summary of app.py."))),
        (
            2,
            14,
            None,
            field_varint(1, 14) + field_varint(4, 3) + field_bytes(19, field_text(2, "/compact") + field_bytes(3, slash_item)),
        ),
        (3, 101, None, field_varint(1, 101) + field_varint(4, 3) + field_bytes(114, field_text(1, "[Notice] restart"))),
        (4, 23, cp_meta, field_varint(1, 23) + field_varint(4, 3) + field_bytes(5, cp_meta) + field_bytes(30, cp_payload)),
    ]
    with closing(sqlite3.connect(str(db_path))) as conn:
        conn.executescript(_DDL)
        conn.execute("INSERT INTO trajectory_meta VALUES ('traj-cp', ?, 4, 17)", (conv_id,))
        conn.executemany(
            "INSERT INTO steps (idx, step_type, status, has_subtrajectory, metadata, step_payload, step_format) "
            "VALUES (?, ?, 3, 0, ?, ?, 0)",
            rows,
        )
        conn.commit()
    return db_path


def test_antigravity_checkpoint_step_reads_filters_compact_and_round_trips_natively(tmp_path: Path) -> None:
    from rehitch.domain.schemas.events import CompactionEvent
    from rehitch.services.normalization import normalize_turn_boundary

    cli_home = tmp_path / "agy_cp_cli"
    (cli_home / "conversations").mkdir(parents=True, exist_ok=True)
    app_home = tmp_path / "agy_cp_app"
    app_home.mkdir(parents=True, exist_ok=True)
    claude_home = tmp_path / "claude_cp_home"
    claude_home.mkdir(parents=True, exist_ok=True)

    conv_id = "ca1b9fcb-f3ec-4d92-a2e4-723346239a7f"
    db_path = _seed_native_checkpoint_db(cli_home, conv_id)
    agy = AntigravityAdapter(
        antigravity_cli_home=cli_home,
        antigravity_home=app_home,
        cli_version_probe=lambda: "agy 1.5.31",
    )
    claude = ClaudeAdapter(claude_home=claude_home)

    parsed = agy.read_session(str(db_path))
    users = [ev for ev in parsed.events if isinstance(ev, UserMessageEvent)]
    comps = [ev for ev in parsed.events if isinstance(ev, CompactionEvent)]
    assert [u.text for u in users] == ["Summarize app.py"]
    assert len(comps) == 1
    assert comps[0].auto is False
    assert "Compacted task state for app.py." in comps[0].summary_text
    assert comps[0].timestamp is not None
    _, trimmed = normalize_turn_boundary(parsed)
    assert trimmed == 0

    service = TransferService(
        adapters={"antigravity": agy, "claude": claude},
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives"),
    )
    to_claude = service.transfer(str(db_path), "antigravity", TransferOptions(target_harness="claude"))
    assert to_claude.verification.verified is True
    assert to_claude.counts.compactions_emitted == 1
    assert to_claude.counts.interrupted_events_trimmed == 0

    back_to_agy = service.transfer(to_claude.target_path, "claude", TransferOptions(target_harness="antigravity"))
    assert back_to_agy.verification.verified is True
    assert back_to_agy.counts.compactions_emitted == 1
    with closing(sqlite3.connect(back_to_agy.target_path)) as conn:
        cp_rows = conn.execute("SELECT idx, status, metadata, step_payload FROM steps WHERE step_type = 23").fetchall()
    assert len(cp_rows) == 1
    cp_idx, cp_status, cp_meta_raw, cp_step_raw = cp_rows[0]
    assert cp_status == 3 and cp_meta_raw is not None
    cp_outer = decode_fields(cp_step_raw)
    cp_inner = decode_fields(first_bytes(cp_outer, 30) or b"")
    assert "Compacted task state for app.py." in (first_text(cp_inner, 5) or "")
    assert first_varint(cp_inner, 12) == cp_idx
    assert first_varint(cp_inner, 24) == 1


def test_jetski_transcript_cut_off_mid_record_keeps_its_complete_records(tmp_path: Path) -> None:
    cli_home, app_home, _ = _build_native_antigravity_store(tmp_path)
    transcript = app_home / "brain" / CONV_ID / ".system_generated" / "logs" / "transcript.jsonl"
    transcript.write_bytes(transcript.read_bytes().rstrip()[:-12])

    parsed = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home).read_session(str(transcript))

    assert parsed.raw_record_count == 4
    assert [ev.text for ev in parsed.events if isinstance(ev, AssistantMessageEvent)] == [
        "Checking Jetski logs and delegating read-only research."
    ]
    assert [ev.tool_name for ev in parsed.events if isinstance(ev, ToolExchangeEvent)] == ["view_file"]


def test_antigravity_arguments_hiding_half_a_character_as_an_escape_are_mended(tmp_path: Path) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    # Both spellings are 15 bytes long, so the length-prefixed records around them stay valid.
    whole, half = b'{"path":"a.py"}', b'{"p": "\\ud83d"}'
    with closing(sqlite3.connect(str(db_path))) as conn:
        rows = conn.execute("SELECT idx, metadata, step_payload FROM steps").fetchall()
        conn.executemany(
            "UPDATE steps SET metadata = ?, step_payload = ? WHERE idx = ?",
            [(meta and bytes(meta).replace(whole, half), bytes(load).replace(whole, half), idx) for idx, meta, load in rows],
        )
        conn.commit()

    parsed = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home).read_session(str(db_path))

    arguments = [ev.arguments_json for ev in parsed.events if isinstance(ev, ToolExchangeEvent)]
    assert '{"p": "\\ufffd"}' in arguments
    assert not any("ud83d" in text for text in arguments)


def test_attachment_marker_encodes_when_the_store_folder_has_an_undecodable_name() -> None:
    from rehitch.adapters.harnesses.antigravity.brain_io import stage_attachment
    from rehitch.domain.schemas.events import MediaAttachment

    image = MediaAttachment(mime_type="image/png", base64_data="aW1n", filename="logo.png")
    _, marker = stage_attachment(image, 0, Path("/store-\udce9/attachments"))

    assert "store-\ufffd" in marker


@pytest.mark.parametrize(
    ("references", "belongs"),
    [
        (["file:///work/client-b/api/src/main.py"], True),
        (["/work/client-b"], True),
        (["/work/client-a/api", "/work/client-b/api"], True),
        (["api"], True),
        (["https://github.com/client-b/api"], True),
        (["api", "/home/me/.gemini/antigravity/brain/x/task.md"], True),
        (["/work/client-a/api"], False),
        (["api", "file:///work/client-a/web/index.ts"], False),
        (["file:///D:/work/client-a/api"], False),
        (["src/main.py"], False),
        (["/usr/share/api"], False),
    ],
)
def test_antigravity_knowledge_of_a_project_with_the_same_folder_name_stays_out(
    tmp_path: Path, references: list[str], belongs: bool
) -> None:
    from rehitch.adapters.harnesses.antigravity.knowledge_reader import read_knowledge_memories

    entry = tmp_path / "knowledge" / "note"
    entry.mkdir(parents=True)
    (entry / "metadata.json").write_text(
        json.dumps({"title": "Note", "summary": "Text", "references": [{"uri": ref} for ref in references]}),
        encoding="utf-8",
    )
    assert bool(read_knowledge_memories(tmp_path, "/work/client-b/api", CONV_ID)) is belongs


def test_antigravity_knowledge_reaches_a_workspace_inside_a_system_folder(tmp_path: Path) -> None:
    from rehitch.adapters.harnesses.antigravity.knowledge_reader import read_knowledge_memories

    entry = tmp_path / "knowledge" / "note"
    entry.mkdir(parents=True)
    meta = {"title": "Note", "summary": "Text", "references": ["/usr/src/app/main.py"]}
    (entry / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    assert read_knowledge_memories(tmp_path, "/usr/src/app", CONV_ID)


def _media(path: str, name: str) -> bytes:
    # The layout of agy 1.6.4, read from a conversation in which it looked at a picture.
    return field_text(1, "image/png") + field_bytes(2, b"") + field_text(5, path) + field_text(9, name)


def test_pictures_that_agy_looked_at_are_read_from_its_hidden_folder(tmp_path: Path) -> None:
    cli_home, app_home, db_path = _build_native_antigravity_store(tmp_path)
    folder = cli_home / "brain" / CONV_ID / ".tempmediaStorage"
    folder.mkdir(parents=True)
    (folder / "media_1a.png").write_bytes(b"red")
    (folder.parent / "secret.png").write_bytes(b"secret")
    old_home = f"C:/Users/somebody/.gemini/antigravity-cli/brain/{CONV_ID}/.tempmediaStorage"
    seen = b"".join(
        field_bytes(4, _media(f"{old_home}/{name}", shown))
        for name, shown in (("media_1a.png", "red.png"), ("media_2b.png", "gone.png"), ("..", "up.png"), ("../secret.png", "s.png"))
    )
    with closing(sqlite3.connect(db_path)) as conn:
        (idx,) = conn.execute("SELECT MIN(idx) FROM steps WHERE step_type = 132").fetchone()
        shown = field_bytes(140, field_bytes(2, field_text(1, "Showing a picture") + seen))
        conn.execute("UPDATE steps SET step_payload = ? WHERE idx = ?", (shown, idx))
        (first, payload) = conn.execute("SELECT idx, step_payload FROM steps WHERE step_type = 14 ORDER BY idx").fetchone()
        prompt = next(field.value for field in decode_fields(payload) if field.field_number == 19)
        assert isinstance(prompt, bytes)
        pasted = field_bytes(19, prompt + field_bytes(12, _media(f"{old_home}/media_1a.png", "")))
        conn.execute("UPDATE steps SET step_payload = ? WHERE idx = ?", (pasted, first))
        conn.commit()
    events = AntigravityAdapter(antigravity_cli_home=cli_home, antigravity_home=app_home).read_session(str(db_path)).events
    call = next(ev for ev in events if isinstance(ev, ToolExchangeEvent) and ev.output_text.startswith("Showing"))
    assert [(file.filename, base64.b64decode(file.base64_data)) for file in call.output_attachments] == [("red.png", b"red")]
    assert call.output_text.splitlines()[1:] == [
        f"[attachment omitted: image/png ({name})]" for name in ("gone.png", "up.png", "s.png")
    ]
    asked = next(ev for ev in events if isinstance(ev, UserMessageEvent))
    assert [base64.b64decode(file.base64_data) for file in asked.attachments] == [b"red"]
