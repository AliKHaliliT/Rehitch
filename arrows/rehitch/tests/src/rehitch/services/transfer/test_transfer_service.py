import json
import re
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from rehitch.adapters.filesystem import FileTransactionJournal, path_to_file_uri
from rehitch.adapters.harnesses.antigravity import AntigravityAdapter
from rehitch.adapters.harnesses.antigravity.proto_wire import (
    field_bytes,
    field_text,
    field_varint,
)
from rehitch.adapters.harnesses.claude import ClaudeAdapter
from rehitch.adapters.harnesses.codex import CodexAdapter
from rehitch.adapters.harnesses.opencode import IOpenCodeCliBridge, OpenCodeAdapter
from rehitch.core.config import FileKind, RehitchConfig
from rehitch.domain.exceptions import (
    AmbiguousSessionError,
    SessionNotFoundError,
    TargetConflictError,
    VerificationFailedError,
)
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    ReasoningSummaryEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.provenance import HARNESS_IDS, HarnessId, OriginStamp, ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, TurnRange, WrittenTarget
from rehitch.services.formatting import (
    extract_embedded_rehitch_items,
    format_origin_block,
    format_rehitch_event,
)
from rehitch.services.transfer import TransferService

FIXTURES_ROOT = Path(__file__).resolve().parents[4] / "fixtures"


class _MemoryDiskAdapter(IHarnessAdapter):
    def __init__(
        self,
        harness: HarnessId,
        root: Path,
        corrupt_on_write: bool = False,
        existing_target: Path | None = None,
    ) -> None:
        self._harness: HarnessId = harness
        self._root = root
        self._root.mkdir(parents=True, exist_ok=True)
        self._corrupt_on_write = corrupt_on_write
        self._existing_target = existing_target

    def harness_id(self) -> HarnessId:
        return self._harness

    def detect_installation(self) -> tuple[bool, str]:
        return True, "1.0.0"

    def default_token_budget(self) -> int:
        return 160_000

    def list_sessions(self, cwd_filter: str | None = None) -> list[SessionDescriptor]:
        items: list[SessionDescriptor] = []
        for path in sorted(self._root.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if cwd_filter and data.get("cwd") != cwd_filter:
                continue
            items.append(
                SessionDescriptor(
                    session_id=str(data["session_id"]),
                    harness=self._harness,
                    source_path=str(path),
                    cwd=data.get("cwd"),
                    updated_at=data.get("updated_at"),
                )
            )
        return items

    def owns_path(self, path: str) -> bool:
        return Path(path).parent == self._root

    def read_session(self, path_or_id: str) -> CanonicalSession:
        raw = Path(path_or_id).read_text(encoding="utf-8")
        data = json.loads(raw)
        return CanonicalSession.model_validate(data)

    def write_session(
        self,
        session: CanonicalSession,
        origin: OriginStamp,
        options: TransferOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:
        target_id = f"written-{session.session_id}"
        target_path = self._root / f"{target_id}.json"
        if self._existing_target is not None:
            journal.replace_bytes_with_backup(str(self._existing_target), b'{"updated":true}')
        rendered_events: list[TimelineEvent] = []
        first_user_seen = False
        for ev in session.events:
            if isinstance(ev, UserMessageEvent) and not first_user_seen:
                first_user_seen = True
                prefix = format_origin_block(origin, self._harness)
                text = f"{prefix}\n\n{ev.text}"
                if self._corrupt_on_write:
                    text = "DROPPED"
                rendered_events.append(ev.model_copy(update={"text": text}))
            elif isinstance(ev, ReasoningSummaryEvent):
                if ev.summary_text:
                    rendered_events.append(ev)
            else:
                rendered_events.append(ev)

        reconstructed_events: list[TimelineEvent] = []
        collected_origins: list[OriginStamp] = list(session.origin_chain)
        for ev in rendered_events:
            if isinstance(ev, UserMessageEvent):
                origins, extra, clean = extract_embedded_rehitch_items(ev.text)
                if origins:
                    collected_origins = list(origins)
                _ = format_rehitch_event
                reconstructed_events.append(ev.model_copy(update={"text": clean}))
            else:
                reconstructed_events.append(ev)

        payload = session.model_copy(
            update={
                "session_id": target_id,
                "source_harness": self._harness,
                "source_path": str(target_path),
                "origin_chain": tuple(collected_origins),
                "events": tuple(reconstructed_events if not self._corrupt_on_write else [
                    ev for ev in rendered_events if not isinstance(ev, AssistantMessageEvent)
                ]),
            }
        )
        journal.write_bytes_exclusive(str(target_path), payload.model_dump_json().encode("utf-8"))
        return WrittenTarget(
            target_harness=self._harness,
            target_session_id=target_id,
            primary_path=str(target_path),
            resume_command=self.resume_command(target_id, origin.cwd),
        )

    def resume_command(self, target_session_id: str, cwd: str | None) -> str:
        return f"{self._harness} --resume {target_session_id}"


def _seed_source(src_dir: Path, session_id: str = "abcdef123456") -> Path:
    ref = ProvenanceRef(source_harness="claude", source_session_id=session_id, record_index=0)
    session = CanonicalSession(
        session_id=session_id,
        source_harness="claude",
        source_path=str(src_dir / f"{session_id}.json"),
        source_sha256="c" * 64,
        cwd="/workspace/repo",
        updated_at="2026-12-07T00:00:00Z",
        events=(
            UserMessageEvent(text="Hello", turn_index=0, provenance=ref),
            ReasoningSummaryEvent(summary_text="Checked files", turn_index=0, provenance=ref),
            AssistantMessageEvent(text="All good.", turn_index=0, provenance=ref),
        ),
        raw_record_count=3,
    )
    path = src_dir / f"{session_id}.json"
    path.write_text(session.model_dump_json(), encoding="utf-8")
    return path


def test_successful_transfer_and_dry_run(tmp_path: Path) -> None:
    src_dir = tmp_path / "claude"
    dst_dir = tmp_path / "codex"
    archives = tmp_path / "archives"
    src_dir.mkdir()
    _seed_source(src_dir)

    adapters: dict[HarnessId, IHarnessAdapter] = {
        "claude": _MemoryDiskAdapter("claude", src_dir),
        "codex": _MemoryDiskAdapter("codex", dst_dir),
    }
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    dry = service.transfer(
        source_spec="abcdef",
        source_harness=None,
        options=TransferOptions(target_harness="codex", dry_run=True),
    )
    assert dry.dry_run is True
    assert list(dst_dir.glob("*.json")) == []

    outcome = service.transfer(
        source_spec="abcdef",
        source_harness=None,
        options=TransferOptions(target_harness="codex"),
    )
    assert outcome.verification.verified is True
    assert outcome.target_harness == "codex"
    assert Path(outcome.target_path).exists()


def test_failed_verification_rolls_back_all_target_writes(tmp_path: Path) -> None:
    src_dir = tmp_path / "claude"
    dst_dir = tmp_path / "codex"
    archives = tmp_path / "archives"
    src_dir.mkdir()
    dst_dir.mkdir()
    _seed_source(src_dir, session_id="abcdef123456")

    existing_sidecar = dst_dir / "MEMORY.md"
    original_bytes = b"# Existing user notes\n"
    existing_sidecar.write_bytes(original_bytes)

    adapters: dict[HarnessId, IHarnessAdapter] = {
        "claude": _MemoryDiskAdapter("claude", src_dir),
        "codex": _MemoryDiskAdapter(
            "codex",
            dst_dir,
            corrupt_on_write=True,
            existing_target=existing_sidecar,
        ),
    }
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    with pytest.raises(VerificationFailedError) as exc_info:
        service.transfer(
            source_spec="abcdef123456",
            source_harness="claude",
            options=TransferOptions(target_harness="codex"),
        )
    assert exc_info.value.exit_code == 4
    assert existing_sidecar.read_bytes() == original_bytes
    assert list(dst_dir.glob("written-*.json")) == []
    assert list(dst_dir.glob("*.rehitch-bak-*")) == []


def test_lookup_errors_and_target_conflict(tmp_path: Path) -> None:
    src_dir = tmp_path / "claude"
    dst_dir = tmp_path / "codex"
    archives = tmp_path / "archives"
    src_dir.mkdir()
    _seed_source(src_dir, "shared111111")
    _seed_source(src_dir, "shared222222")

    adapters: dict[HarnessId, IHarnessAdapter] = {
        "claude": _MemoryDiskAdapter("claude", src_dir),
        "codex": _MemoryDiskAdapter("codex", dst_dir),
    }
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    with pytest.raises(AmbiguousSessionError) as amb:
        service.resolve_source("shared")
    assert amb.value.candidates == ("claude:shared111111", "claude:shared222222")

    with pytest.raises(SessionNotFoundError):
        service.resolve_source("missing-session")

    service.transfer("shared111111", "claude", TransferOptions(target_harness="codex"))
    with pytest.raises(TargetConflictError) as conflict:
        service.transfer("shared111111", "claude", TransferOptions(target_harness="codex"))
    assert conflict.value.exit_code == 3


class _OfflineOpenCodeBridge(IOpenCodeCliBridge):
    def detect_version(self) -> str | None:
        return None

    def import_bundle(self, bundle_path: Path, directory: str) -> None:
        _ = bundle_path

    def export_bundle(self, session_id: str) -> str:
        return session_id

    def delete_session(self, session_id: str) -> None:
        return None


_AGY_CONV_ID = "55555555-5555-4555-8555-555555555555"
_AGY_TRAJ_ID = "66666666-6666-4666-8666-666666666666"
_SIGNATURE_SENTINELS = (
    b"sig-secret-claude-123",
    b"OPAQUE_CLAUDE_BLOB",
    b"ENCRYPTED-CODEX-SECRET-BLOB",
    b"FAKE_GEMINI_THOUGHT_SIG",
    b"FAKE_OPENCODE_PROV_STATE",
)


def _seed_four_harness_env(tmp_path: Path) -> tuple[dict[HarnessId, IHarnessAdapter], dict[HarnessId, str], Path]:
    claude_home = tmp_path / "claude_home"
    codex_home = tmp_path / "codex_home"
    agy_cli_home = tmp_path / "agy_cli_home"
    agy_app_home = tmp_path / "agy_app_home"
    oc_home = tmp_path / "opencode_home"
    archives = tmp_path / "archives"

    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    shutil.copytree(FIXTURES_ROOT / "codex", codex_home)
    shutil.copytree(FIXTURES_ROOT / "antigravity" / "antigravity_home", agy_app_home)
    shutil.copytree(FIXTURES_ROOT / "opencode", oc_home)

    (agy_cli_home / "conversations").mkdir(parents=True, exist_ok=True)
    ws_uri = path_to_file_uri("/workspace/demo")
    meta_blob = (
        field_bytes(1, field_text(1, ws_uri))
        + field_bytes(2, field_varint(1, 1_796_640_000))
        + field_text(6, _AGY_CONV_ID)
        + field_text(7, ws_uri)
        + field_text(18, "antigravity-cli")
    )
    step0 = field_varint(1, 14) + field_varint(4, 3) + field_bytes(19, field_text(2, "Check Antigravity lock flow"))
    call1 = field_text(1, "agy-c1") + field_text(2, "read_file") + field_text(3, '{"path":"auth.py"}')
    step1 = (
        field_varint(1, 15)
        + field_varint(4, 3)
        + field_bytes(
            20,
            field_text(1, "Checking Antigravity lock file.")
            + field_text(3, "Checking Antigravity thinking trace.")
            + field_bytes(9, b"FAKE_GEMINI_THOUGHT_SIG_MATRIX")
            + field_text(6, "msg-m1")
            + field_bytes(7, call1),
        )
    )
    step2 = (
        field_varint(1, 132)
        + field_varint(4, 3)
        + field_bytes(5, field_bytes(4, call1))
        + field_bytes(
            140,
            field_bytes(1, field_text(1, "path") + field_text(2, '"auth.py"'))
            + field_bytes(2, field_text(1, "def check(): return True")),
        )
    )
    step3 = field_varint(1, 15) + field_varint(4, 3) + field_bytes(20, field_text(1, "Antigravity matrix reply."))
    with closing(sqlite3.connect(str(agy_cli_home / "conversations" / f"{_AGY_CONV_ID}.db"))) as conn:
        conn.executescript(
            """
            CREATE TABLE trajectory_meta (trajectory_id TEXT PRIMARY KEY, cascade_id TEXT NOT NULL, trajectory_type INTEGER NOT NULL, source INTEGER NOT NULL);
            CREATE TABLE steps (idx INTEGER PRIMARY KEY, step_type INTEGER NOT NULL, status INTEGER NOT NULL, has_subtrajectory INTEGER NOT NULL DEFAULT 0, metadata BLOB, error_details BLOB, permissions BLOB, task_details BLOB, render_info BLOB, step_payload BLOB NOT NULL, step_format INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE gen_metadata (idx INTEGER PRIMARY KEY, data BLOB NOT NULL);
            CREATE TABLE executor_metadata (id TEXT PRIMARY KEY, data BLOB NOT NULL);
            CREATE TABLE parent_references (id TEXT PRIMARY KEY, data BLOB NOT NULL);
            CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB NOT NULL);
            CREATE TABLE battle_mode_infos (id TEXT PRIMARY KEY, data BLOB NOT NULL);
            """
        )
        conn.execute("INSERT INTO trajectory_meta VALUES (?, ?, 4, 17)", (_AGY_TRAJ_ID, _AGY_CONV_ID))
        conn.execute("INSERT INTO trajectory_metadata_blob VALUES ('main', ?)", (meta_blob,))
        conn.executemany(
            "INSERT INTO steps (idx, step_type, status, has_subtrajectory, metadata, step_payload, step_format) VALUES (?, ?, 3, 0, ?, ?, 0)",
            [(0, 14, None, step0), (1, 15, None, step1), (2, 132, field_bytes(4, call1), step2), (3, 15, None, step3)],
        )
        conn.commit()

    adapters: dict[HarnessId, IHarnessAdapter] = {
        "claude": ClaudeAdapter(claude_home=claude_home),
        "codex": CodexAdapter(codex_home=codex_home),
        "antigravity": AntigravityAdapter(
            antigravity_cli_home=agy_cli_home,
            antigravity_home=agy_app_home,
            cli_version_probe=lambda: "agy 1.4.12",
        ),
        "opencode": OpenCodeAdapter(
            opencode_db_path=oc_home / "missing.db",
            bundles_dir=oc_home / "bundles",
            cli_bridge=_OfflineOpenCodeBridge(),
        ),
    }
    seeds: dict[HarnessId, str] = {
        "claude": "11111111-1111-4111-8111-111111111111",
        "codex": "22222222-2222-4222-8222-222222222222",
        "antigravity": _AGY_CONV_ID,
        "opencode": "ses_88888888888848888888888888888888",
    }
    return adapters, seeds, archives


def test_all_sixteen_routes_preserve_chronological_provenance(tmp_path: Path) -> None:
    adapters, seeds, archives = _seed_four_harness_env(tmp_path)
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )
    completed = 0
    for src in HARNESS_IDS:
        for dst in HARNESS_IDS:
            outcome = service.transfer(
                seeds[src],
                src,
                TransferOptions(target_harness=dst),
            )
            assert outcome.verification.verified is True
            re_read = adapters[dst].read_session(outcome.target_path)
            assert re_read.origin_chain
            assert re_read.origin_chain[-1].source_harness == src
            completed += 1
    assert completed == 16


def test_all_sixteen_routes_strip_cryptographic_signatures(tmp_path: Path) -> None:
    adapters, seeds, archives = _seed_four_harness_env(tmp_path)
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )
    for src in HARNESS_IDS:
        for dst in HARNESS_IDS:
            outcome = service.transfer(
                seeds[src],
                src,
                TransferOptions(target_harness=dst),
            )
            raw = Path(outcome.target_path).read_bytes()
            for sentinel in _SIGNATURE_SENTINELS:
                assert sentinel not in raw


def test_multi_hop_chains_preserve_origin_without_nesting(tmp_path: Path) -> None:
    adapters, seeds, archives = _seed_four_harness_env(tmp_path)
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )
    stacked_prefix = re.compile(r"rehitch__(?:claude|codex|antigravity|opencode)__rehitch__")
    chains_checked = 0

    for h1 in HARNESS_IDS:
        for h2 in HARNESS_IDS:
            hop1 = service.transfer(seeds[h1], h1, TransferOptions(target_harness=h2))
            assert hop1.verification.verified is True
            for h3 in HARNESS_IDS:
                hop2 = service.transfer(hop1.target_path, h2, TransferOptions(target_harness=h3))
                assert hop2.verification.verified is True
                final_session = adapters[h3].read_session(hop2.target_path)
                assert len(final_session.origin_chain) == 2
                assert [stamp.source_harness for stamp in final_session.origin_chain] == [h1, h2]
                for ev in final_session.events:
                    if isinstance(ev, (UserMessageEvent, AssistantMessageEvent)):
                        assert "<rehitch-origin" not in ev.text
                        assert "<rehitch-event" not in ev.text
                    if isinstance(ev, ToolExchangeEvent):
                        assert not stacked_prefix.search(ev.tool_name)
                chains_checked += 1
    assert chains_checked == 64

    # Full 4-harness chain: antigravity -> claude -> codex -> opencode.
    s1 = service.transfer(seeds["antigravity"], "antigravity", TransferOptions(target_harness="claude"))
    s2 = service.transfer(s1.target_path, "claude", TransferOptions(target_harness="codex"))
    s3 = service.transfer(s2.target_path, "codex", TransferOptions(target_harness="opencode"))
    end_session = adapters["opencode"].read_session(s3.target_path)
    assert [stamp.source_harness for stamp in end_session.origin_chain] == [
        "antigravity",
        "claude",
        "codex",
    ]


def test_transfer_service_cwd_override_with_explicit_id_and_utc_latest_sort(tmp_path: Path) -> None:
    src_dir = tmp_path / "claude"
    dst_dir = tmp_path / "codex"
    archives = tmp_path / "archives"
    src_dir.mkdir()

    ref = ProvenanceRef(source_harness="claude", source_session_id="older111", record_index=0)
    # Mixed ISO formats where ASCII sort gets ordering wrong: "...00Z" > "...00.999Z" in ASCII,
    # and space-separated "2026-12-07 01:00:00+00:00" loses to "2026-12-07T00:00:00Z" in ASCII!
    older = CanonicalSession(
        session_id="older111",
        source_harness="claude",
        source_path=str(src_dir / "older111.json"),
        source_sha256="1" * 64,
        cwd="/workspace/original",
        updated_at="2026-12-07T00:00:00Z",
        events=(
            UserMessageEvent(text="Older", turn_index=0, provenance=ref),
            AssistantMessageEvent(text="Older reply", turn_index=0, provenance=ref),
        ),
        raw_record_count=2,
    )
    newer = CanonicalSession(
        session_id="newer222",
        source_harness="claude",
        source_path=str(src_dir / "newer222.json"),
        source_sha256="2" * 64,
        cwd="/workspace/original",
        updated_at="2026-12-07 01:00:00+00:00",
        events=(
            UserMessageEvent(text="Newer", turn_index=0, provenance=ref),
            AssistantMessageEvent(text="Newer reply", turn_index=0, provenance=ref),
        ),
        raw_record_count=2,
    )
    (src_dir / "older111.json").write_text(older.model_dump_json(), encoding="utf-8")
    (src_dir / "newer222.json").write_text(newer.model_dump_json(), encoding="utf-8")

    service = TransferService(
        adapters={
            "claude": _MemoryDiskAdapter("claude", src_dir),
            "codex": _MemoryDiskAdapter("codex", dst_dir),
        },
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    # C1: Explicit session ID with cwd_override targeting a DIFFERENT folder must NOT fail lookup.
    moved = service.transfer(
        source_spec="older111",
        source_harness="claude",
        options=TransferOptions(target_harness="codex", cwd_override="/workspace/brand-new"),
    )
    assert moved.verification.verified is True
    assert moved.effective_cwd == "/workspace/brand-new"

    # H5: --latest compares parsed UTC timestamps instead of ASCII strings.
    latest_adapter, latest_path = service.resolve_source("--latest", source_harness="claude")
    assert latest_adapter.harness_id() == "claude"
    assert latest_path.endswith("newer222.json")


def test_session_cut_off_mid_reply_reaches_every_other_harness_on_its_last_settled_turn(tmp_path: Path) -> None:
    from rehitch.domain.schemas.events import InterruptedTurnEvent

    adapters, _, archives = _seed_four_harness_env(tmp_path)
    session_id = "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa"
    turns = [
        ("user", "Fix the parser."),
        ("assistant", [{"type": "text", "text": "Parser fixed."}]),
        ("user", "Now add tests."),
        ("assistant", [{"type": "text", "text": "HALF-WRITTEN-REPLY goes on"}]),
    ]
    raw = "\n".join(
        json.dumps(
            {
                "type": role,
                "uuid": f"r{idx}",
                "parentUuid": f"r{idx - 1}" if idx else None,
                "sessionId": session_id,
                "cwd": "/workspace/demo",
                "timestamp": f"2026-12-07T09:00:0{idx}.000Z",
                "message": {"role": role, "content": content},
            }
        )
        for idx, (role, content) in enumerate(turns)
    )
    source = tmp_path / "claude_home" / "projects" / "-workspace-demo" / f"{session_id}.jsonl"
    source.write_text(raw[: raw.index(" goes on")], encoding="utf-8")
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    for target in HARNESS_IDS:
        if target == "claude":
            continue
        outcome = service.transfer(session_id, "claude", TransferOptions(target_harness=target))
        assert outcome.verification.verified is True
        assert outcome.counts.interrupted_events_trimmed == 1
        assert b"HALF-WRITTEN-REPLY" not in Path(outcome.target_path).read_bytes()
        written = adapters[target].read_session(outcome.target_path)
        assert [ev.text for ev in written.events if isinstance(ev, (UserMessageEvent, AssistantMessageEvent))] == [
            "Fix the parser.",
            "Parser fixed.",
        ]
        (marker,) = [ev for ev in written.events if isinstance(ev, InterruptedTurnEvent)]
        assert marker.partial_user_preview == "Now add tests."


# How half a character and the whole emoji after it must read once a session has been loaded.
_MENDED = "\ufffd \U0001f600"
_HALF_CHARACTER_PLACES: dict[HarnessId, tuple[str, ...]] = {
    "claude": ("user text", "reasoning", "assistant text", "tool output", "compaction summary", "checklist"),
    "codex": ("user text", "reasoning", "assistant text", "tool output", "compaction summary"),
    "antigravity": ("user text", "reasoning", "assistant text", "tool output", "memory title", "memory"),
    "opencode": ("user text", "reasoning", "assistant text", "tool output", "compaction summary"),
}


def _seed_half_character_stores(root: Path) -> dict[HarnessId, IHarnessAdapter]:
    shutil.copytree(FIXTURES_ROOT / "lone_surrogates", root)
    return {
        "claude": ClaudeAdapter(claude_home=root / "claude"),
        "codex": CodexAdapter(codex_home=root / "codex"),
        "antigravity": AntigravityAdapter(
            antigravity_cli_home=root / "antigravity_cli",
            antigravity_home=root / "antigravity",
            cli_version_probe=lambda: "agy 1.4.12",
        ),
        "opencode": OpenCodeAdapter(
            opencode_db_path=root / "opencode" / "missing.db",
            bundles_dir=root / "opencode" / "bundles",
            cli_bridge=_OfflineOpenCodeBridge(),
        ),
    }


@pytest.mark.parametrize("source", HARNESS_IDS)
def test_text_cut_inside_a_character_reaches_every_harness_mended(tmp_path: Path, source: HarnessId) -> None:
    adapters = _seed_half_character_stores(tmp_path / "stores")
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives"),
    )
    (listed,) = adapters[source].list_sessions()
    assert listed.title == f"title {_MENDED}"

    for target in HARNESS_IDS:
        outcome = service.transfer(
            listed.session_id, source, TransferOptions(target_harness=target, include_reasoning=True)
        )
        assert outcome.verification.verified is True
        written = adapters[target].read_session(outcome.target_path)
        held = json.dumps(written.model_dump(mode="json"), ensure_ascii=False)
        assert [place for place in _HALF_CHARACTER_PLACES[source] if f"{place} {_MENDED}" not in held] == []
        assert written.title == f"title {_MENDED}"
        (tool,) = [ev for ev in written.events if isinstance(ev, ToolExchangeEvent)]
        assert json.loads(tool.arguments_json) == {"command": f"tool arguments {_MENDED}"}
        # Reading mends what it reads, so only the file itself shows a half left behind as an escape.
        halves = re.sub(rb"\\+ud83d\\+ude00", b"", Path(outcome.target_path).read_bytes())
        assert b"ud83d" not in halves


def test_session_under_names_no_text_can_hold_opens_and_reaches_every_harness(tmp_path: Path) -> None:
    adapters = _seed_half_character_stores(tmp_path / "stores")
    home = tmp_path / "home-\udce9"
    try:
        shutil.copytree(FIXTURES_ROOT / "lone_surrogates" / "claude", home)
        note = home / "projects" / "-workspace-demo" / "memory" / "note-\udce9.md"
        note.parent.mkdir()
        note.write_text("Use Decimal.\n", encoding="utf-8")
    except (OSError, UnicodeError):
        pytest.skip("this filesystem refuses a name that is not valid Unicode")
    adapters["claude"] = ClaudeAdapter(claude_home=home)
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives"),
    )
    (listed,) = adapters["claude"].list_sessions()
    assert Path(listed.source_path).is_file()
    exact, mended = "/workspace/demo-\udce9", "/workspace/demo-\ufffd"

    for target in HARNESS_IDS:
        outcome = service.transfer(
            listed.source_path,
            "claude",
            TransferOptions(target_harness=target, cwd_override=exact, sync_memories=True),
        )
        assert outcome.verification.verified is True
        written = adapters[target].read_session(outcome.target_path)
        assert written.cwd == (exact if target in {"claude", "opencode"} else mended)
        assert written.origin_chain[-1].source_path == listed.source_path.replace("\udce9", "\ufffd")


def _write_multi_compacted_claude_jsonl(claude_home: Path, session_id: str) -> Path:
    proj = claude_home / "projects" / "-workspace-compact-demo"
    proj.mkdir(parents=True, exist_ok=True)
    path = proj / f"{session_id}.jsonl"
    big = "context " * 350
    cwd = "/workspace/compact-demo"
    rows = [
        {"type": "user", "uuid": "u0", "parentUuid": None, "sessionId": session_id, "cwd": cwd, "timestamp": "2026-12-07T09:00:00.000Z", "message": {"role": "user", "content": "Initial goal"}},
        {"type": "assistant", "uuid": "a0", "parentUuid": "u0", "sessionId": session_id, "cwd": cwd, "timestamp": "2026-12-07T09:00:01.000Z", "message": {"id": "m0", "role": "assistant", "model": "claude-sonnet-4-5", "content": [{"type": "text", "text": "Initial reply"}]}},
        {"type": "user", "uuid": "u1", "parentUuid": "a0", "sessionId": session_id, "cwd": cwd, "timestamp": "2026-12-07T09:01:00.000Z", "message": {"role": "user", "content": big}},
        {"type": "assistant", "uuid": "a1", "parentUuid": "u1", "sessionId": session_id, "cwd": cwd, "timestamp": "2026-12-07T09:01:05.000Z", "message": {"id": "m1", "role": "assistant", "model": "claude-sonnet-4-5", "content": [{"type": "text", "text": big}]}},
        {"type": "system", "subtype": "compact_boundary", "uuid": "cb1", "parentUuid": None, "logicalParentUuid": "a1", "sessionId": session_id, "cwd": cwd, "timestamp": "2026-12-07T09:02:00.000Z", "compactMetadata": {"trigger": "auto"}},
        {"type": "user", "isCompactSummary": True, "uuid": "cs1", "parentUuid": "cb1", "sessionId": session_id, "cwd": cwd, "timestamp": "2026-12-07T09:02:01.000Z", "message": {"role": "user", "content": "Exact LLM checkpoint #1"}},
        {"type": "user", "uuid": "u2", "parentUuid": "cs1", "sessionId": session_id, "cwd": cwd, "timestamp": "2026-12-07T09:03:00.000Z", "message": {"role": "user", "content": big}},
        {"type": "system", "subtype": "compact_boundary", "uuid": "cb2", "parentUuid": None, "logicalParentUuid": "u2", "sessionId": session_id, "cwd": cwd, "timestamp": "2026-12-07T09:04:00.000Z", "compactMetadata": {"trigger": "auto"}},
        {"type": "user", "isCompactSummary": True, "uuid": "cs2", "parentUuid": "cb2", "sessionId": session_id, "cwd": cwd, "timestamp": "2026-12-07T09:04:01.000Z", "message": {"role": "user", "content": "Exact LLM checkpoint #2"}},
        {"type": "user", "uuid": "u3", "parentUuid": "cs2", "sessionId": session_id, "cwd": cwd, "timestamp": "2026-12-07T09:05:00.000Z", "message": {"role": "user", "content": "Live prompt after compaction 2"}},
        {"type": "assistant", "uuid": "a3", "parentUuid": "u3", "sessionId": session_id, "cwd": cwd, "timestamp": "2026-12-07T09:05:05.000Z", "message": {"id": "m3", "role": "assistant", "model": "claude-sonnet-4-5", "content": [{"type": "text", "text": "Live answer after compaction 2"}]}},
    ]
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return path


def test_multi_compacted_transfer_keeps_every_compaction(tmp_path: Path) -> None:
    adapters, _, archives = _seed_four_harness_env(tmp_path)
    sid = "99999999-9999-4999-8999-999999999999"
    src_path = _write_multi_compacted_claude_jsonl(tmp_path / "claude_home", sid)

    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    to_claude = service.transfer(str(src_path), "claude", TransferOptions(target_harness="claude", max_tokens=600))
    assert to_claude.verification.verified is True
    assert to_claude.archive_path is None
    assert to_claude.counts.compactions_emitted == 2

    to_opencode = service.transfer(str(src_path), "claude", TransferOptions(target_harness="opencode", max_tokens=600))
    assert to_opencode.verification.verified is True
    assert to_opencode.archive_path is None
    assert to_opencode.counts.compactions_emitted == 2


def test_model_aware_budget_supports_1m_claude_and_gemini_in_opencode(tmp_path: Path) -> None:
    cfg = RehitchConfig()
    assert cfg.budget_for("claude", "claude-opus-4-6[1m]") == 800_000
    assert cfg.budget_for("claude", "claude-sonnet-4-5") == 160_000
    assert cfg.budget_for("opencode", "gemini-3.1-pro") == 800_000
    assert cfg.budget_for("opencode", "claude-opus-4-7[1m]") == 800_000

    custom = RehitchConfig(max_tokens_by_harness={"claude": 50_000})
    assert custom.budget_for("claude", "claude-opus-4-6[1m]") == 50_000

    # End-to-end: a ~175k-token claude-opus-4-6[1m] session exceeds 160k yet fits under 800k without archiving.
    src_dir = tmp_path / "src_1m"
    dst_dir = tmp_path / "dst_1m"
    src_dir.mkdir()
    ref = ProvenanceRef(source_harness="claude", source_session_id="m1-large", record_index=0)
    large_body = "word " * 175_000
    session_1m = CanonicalSession(
        session_id="m1-large",
        source_harness="claude",
        source_path=str(src_dir / "m1-large.json"),
        source_sha256="a" * 64,
        primary_model="claude-opus-4-6[1m]",
        events=(
            UserMessageEvent(text="Start", turn_index=0, provenance=ref),
            AssistantMessageEvent(text=large_body, model="claude-opus-4-6[1m]", turn_index=0, provenance=ref),
            UserMessageEvent(text="Follow-up", turn_index=1, provenance=ref),
            AssistantMessageEvent(text="Done", model="claude-opus-4-6[1m]", turn_index=1, provenance=ref),
        ),
        raw_record_count=4,
    )
    (src_dir / "m1-large.json").write_text(session_1m.model_dump_json(), encoding="utf-8")

    service = TransferService(
        adapters={
            "claude": _MemoryDiskAdapter("claude", dst_dir),
            "codex": _MemoryDiskAdapter("codex", src_dir),
        },
        config=cfg,
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives_1m"),
    )
    outcome = service.transfer(
        str(src_dir / "m1-large.json"),
        "codex",
        TransferOptions(target_harness="claude"),
    )
    assert outcome.verification.verified is True
    assert outcome.archive_path is None
    assert outcome.estimated_tokens > 160_000


def test_antigravity_default_budget_stays_safe_for_200k_models_unless_overridden(tmp_path: Path) -> None:
    cfg = RehitchConfig()
    assert cfg.budget_for("antigravity") == 160_000
    assert cfg.budget_for("antigravity", "gemini-3.1-pro") == 160_000
    assert cfg.budget_for("antigravity", "claude-opus-4-6[1m]") == 160_000
    assert RehitchConfig(max_tokens_by_harness={"antigravity": 800_000}).budget_for("antigravity") == 800_000

    src_dir = tmp_path / "src_agy_safe"
    dst_dir = tmp_path / "dst_agy_safe"
    src_dir.mkdir()
    ref = ProvenanceRef(source_harness="claude", source_session_id="agy-175k", record_index=0)
    large_turn = "word " * 175_000
    session = CanonicalSession(
        session_id="agy-175k",
        source_harness="claude",
        source_path=str(src_dir / "agy-175k.json"),
        source_sha256="b" * 64,
        primary_model="gemini-3.1-pro",
        events=(
            UserMessageEvent(text="Turn 0 goal", turn_index=0, provenance=ref),
            AssistantMessageEvent(text="Turn 0 reply", model="gemini-3.1-pro", turn_index=0, provenance=ref),
            UserMessageEvent(text="Turn 1 heavy work", turn_index=1, provenance=ref),
            AssistantMessageEvent(text=large_turn, model="gemini-3.1-pro", turn_index=1, provenance=ref),
            UserMessageEvent(text="Turn 2 final", turn_index=2, provenance=ref),
            AssistantMessageEvent(text="Turn 2 done", model="gemini-3.1-pro", turn_index=2, provenance=ref),
        ),
        raw_record_count=6,
    )
    (src_dir / "agy-175k.json").write_text(session.model_dump_json(), encoding="utf-8")

    service = TransferService(
        adapters={
            "claude": _MemoryDiskAdapter("claude", src_dir),
            "antigravity": _MemoryDiskAdapter("antigravity", dst_dir),
        },
        config=cfg,
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives_agy"),
    )

    default_out = service.transfer(
        str(src_dir / "agy-175k.json"),
        "claude",
        TransferOptions(target_harness="antigravity"),
    )
    assert default_out.verification.verified is True
    assert default_out.archive_path is not None
    assert default_out.estimated_tokens <= 160_000

    # Explicit --max-tokens override lets users target a larger Gemini window when desired.
    tuned_dir = tmp_path / "dst_agy_tuned"
    tuned_service = TransferService(
        adapters={
            "claude": _MemoryDiskAdapter("claude", src_dir),
            "antigravity": _MemoryDiskAdapter("antigravity", tuned_dir),
        },
        config=cfg,
        journal_factory=lambda: FileTransactionJournal(tmp_path / "archives_agy_tuned"),
    )
    tuned_out = tuned_service.transfer(
        str(src_dir / "agy-175k.json"),
        "claude",
        TransferOptions(target_harness="antigravity", max_tokens=800_000),
    )
    assert tuned_out.verification.verified is True
    assert tuned_out.archive_path is None
    assert tuned_out.estimated_tokens > 160_000


def test_claude_target_omits_reasoning_summaries_by_default_and_honors_overrides(tmp_path: Path) -> None:
    adapters, seeds, archives = _seed_four_harness_env(tmp_path)
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    claude_default = service.transfer(
        seeds["antigravity"],
        "antigravity",
        TransferOptions(target_harness="claude"),
    )
    assert claude_default.verification.verified is True
    assert claude_default.counts.reasoning_summaries_inlined == 0
    assert claude_default.counts.opaque_signatures_stripped == 1
    default_raw = Path(claude_default.target_path).read_text(encoding="utf-8")
    assert "reasoning_summary" not in default_raw
    assert "Checking Antigravity thinking trace." not in default_raw

    claude_opt_in = service.transfer(
        seeds["antigravity"],
        "antigravity",
        TransferOptions(target_harness="claude", include_reasoning=True),
    )
    assert claude_opt_in.verification.verified is True
    assert claude_opt_in.counts.reasoning_summaries_inlined == 1
    assert claude_default.estimated_tokens < claude_opt_in.estimated_tokens
    opt_in_raw = Path(claude_opt_in.target_path).read_text(encoding="utf-8")
    assert 'kind=\\"reasoning_summary\\"' in opt_in_raw
    assert "Checking Antigravity thinking trace." in opt_in_raw

    codex_default = service.transfer(
        seeds["antigravity"],
        "antigravity",
        TransferOptions(target_harness="codex"),
    )
    assert codex_default.verification.verified is True
    assert codex_default.counts.reasoning_summaries_inlined == 1
    assert "Checking Antigravity thinking trace." in Path(codex_default.target_path).read_text(encoding="utf-8")

    codex_omitted = service.transfer(
        seeds["antigravity"],
        "antigravity",
        TransferOptions(target_harness="codex", include_reasoning=False),
    )
    assert codex_omitted.verification.verified is True
    assert codex_omitted.counts.reasoning_summaries_inlined == 0
    assert "Checking Antigravity thinking trace." not in Path(codex_omitted.target_path).read_text(encoding="utf-8")


@pytest.mark.parametrize("target", ["claude", "codex", "antigravity", "opencode"])
def test_long_compacted_session_moves_whole_into_every_harness(tmp_path: Path, target: HarnessId) -> None:
    adapters, _, archives = _seed_four_harness_env(tmp_path)
    service = TransferService(
        adapters=adapters, config=RehitchConfig(), journal_factory=lambda: FileTransactionJournal(archives)
    )
    ref = ProvenanceRef(source_harness="claude", source_session_id="long", record_index=0)
    events: list[TimelineEvent] = []
    for turn in range(2):
        events.append(UserMessageEvent(text=f"Question {turn}", turn_index=turn, provenance=ref))
        events.append(AssistantMessageEvent(text=f"Answer {turn}. " + "history " * 3_000, turn_index=turn, provenance=ref))
        events.append(CompactionEvent(summary_text=f"Summary {turn}", auto=True, turn_index=turn, provenance=ref))
    events.append(UserMessageEvent(text="Last question", turn_index=2, provenance=ref))
    events.append(AssistantMessageEvent(text="Last answer", turn_index=2, provenance=ref))
    session = CanonicalSession(
        session_id="long",
        source_harness="claude",
        source_path="/workspace/long.jsonl",
        source_sha256="a" * 64,
        cwd=str(tmp_path),
        events=tuple(events),
        raw_record_count=len(events),
    )
    outcome = service.transfer_loaded_session(session, TransferOptions(target_harness=target, max_tokens=2_000))
    assert outcome.verification.verified is True
    assert outcome.archive_path is None
    moved = adapters[target].read_session(outcome.target_path).events
    assert any(isinstance(ev, AssistantMessageEvent) and ev.text.startswith("Answer 1") for ev in moved)
    assert sum(isinstance(ev, CompactionEvent) for ev in moved) == 2


def _write_claude_records(home: Path, session_id: str, *records: dict[str, object]) -> Path:
    path = home / "projects" / "-workspace-demo" / f"{session_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    parent: str | None = None
    lines = []
    for number, record in enumerate(records):
        base = {"uuid": f"u{number}", "parentUuid": parent, "sessionId": session_id, "cwd": "/workspace/demo"}
        lines.append(json.dumps({**base, "timestamp": f"2026-12-07T09:00:{number:02d}.000Z", **record}))
        parent = f"u{number}"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _claude_said(text: str) -> dict[str, object]:
    message = {"id": f"m-{text}", "role": "assistant", "model": "m", "content": [{"type": "text", "text": text}]}
    return {"type": "assistant", "message": message}


@pytest.mark.parametrize("target", ["codex", "antigravity", "opencode"])
def test_files_and_queued_prompts_of_a_claude_session_reach_every_other_harness(tmp_path: Path, target: HarnessId) -> None:
    adapters, _, archives = _seed_four_harness_env(tmp_path)
    pdf = {"type": "document", "title": "report.pdf", "source": {"type": "base64", "media_type": "application/pdf", "data": "JVBERi0="}}
    linked = {"type": "document", "title": "far.pdf", "source": {"type": "url", "url": "https://example.com/far.pdf"}}
    mention = {"type": "file", "filename": "/workspace/demo/notes.md", "displayPath": "notes.md", "content": {"type": "text", "file": {"content": "Remember the milk."}}}
    queued = {"type": "queued_command", "commandMode": "prompt", "origin": {"kind": "human"}, "prompt": [{"type": "text", "text": "And be quick."}]}
    report = {"type": "queued_command", "commandMode": "task-notification", "origin": {"kind": "task-notification"}, "prompt": "Agent done."}
    path = _write_claude_records(
        tmp_path / "claude_home",
        "77777777-7777-4777-8777-777777777777",
        {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "Read @notes.md"}, pdf, linked]}},
        {"type": "attachment", "attachment": mention},
        _claude_said("Reading."),
        {"type": "attachment", "attachment": report},
        {"type": "attachment", "attachment": queued},
        _claude_said("Done."),
    )
    service = TransferService(adapters, RehitchConfig(), lambda: FileTransactionJournal(archives))
    outcome = service.transfer(str(path), "claude", TransferOptions(target_harness=target))
    assert outcome.verification.verified is True
    first, second = [ev for ev in adapters[target].read_session(outcome.target_path).events if isinstance(ev, UserMessageEvent)]
    assert second.text == "And be quick."
    assert "[file not carried over: far.pdf, its content is not in the session]" in first.text
    names = {item.filename for item in first.attachments}
    if target == "codex":
        assert "Remember the milk." in first.text
        assert "[file not carried over: report.pdf, Codex can't take this type (application/pdf)]" in first.text
        assert (outcome.counts.files_attached, outcome.counts.files_as_text, outcome.counts.files_left_out) == (0, 1, 1)
    else:
        assert {"report.pdf", "notes.md"} <= names
        assert outcome.counts.files_attached == 2


@pytest.mark.parametrize(
    ("target", "chosen", "kept"),
    [("codex", None, False), ("claude", None, True), ("codex", ("images",), True), ("claude", (), False)],
    ids=["settings apply between harnesses", "not within one", "a choice wins", "within one too"],
)
def test_file_settings_leave_a_move_within_one_harness_alone_unless_asked(
    tmp_path: Path, target: HarnessId, chosen: tuple[FileKind, ...] | None, kept: bool
) -> None:
    adapters, _, archives = _seed_four_harness_env(tmp_path)
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}}
    path = _write_claude_records(
        tmp_path / "claude_home",
        "66666666-6666-4666-8666-666666666666",
        {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "See"}, image]}},
        _claude_said("Seen."),
    )
    service = TransferService(adapters, RehitchConfig(files=()), lambda: FileTransactionJournal(archives))
    outcome = service.transfer(str(path), "claude", TransferOptions(target_harness=target, files=chosen))
    assert outcome.verification.verified is True
    assert (outcome.counts.files_attached, outcome.counts.files_left_out) == ((1, 0) if kept else (0, 1))


@pytest.mark.parametrize("target", HARNESS_IDS)
def test_range_of_turns_moves_into_every_harness_and_leaves_the_source_alone(tmp_path: Path, target: HarnessId) -> None:
    adapters, _, archives = _seed_four_harness_env(tmp_path)
    records: list[dict[str, object]] = []
    for n in range(1, 5):
        records += [{"type": "user", "message": {"role": "user", "content": f"Ask {n}"}}, _claude_said(f"Say {n}")]
    path = _write_claude_records(tmp_path / "claude_home", "55555555-5555-4555-8555-555555555555", *records)
    before = path.read_bytes()
    service = TransferService(adapters, RehitchConfig(), lambda: FileTransactionJournal(archives))
    outcome = service.transfer(str(path), "claude", TransferOptions(target_harness=target, turns=TurnRange(first=2, last=3)))
    assert outcome.verification.verified is True
    events = adapters[target].read_session(outcome.target_path).events
    spoken = [ev.text for ev in events if isinstance(ev, (UserMessageEvent, AssistantMessageEvent))]
    assert spoken == ["[Turn 1 of this session was left out.]\n\nAsk 2", "Say 2", "Ask 3", "Say 3"]
    assert path.read_bytes() == before
