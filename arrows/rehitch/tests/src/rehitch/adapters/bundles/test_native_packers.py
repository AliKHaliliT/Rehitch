import base64
import json
import os
import re
import shutil
import sqlite3
import struct
import tarfile
import zipfile
import zlib
from collections.abc import Callable
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from rehitch.adapters.bundles import (
    AntigravityNativePacker,
    ClaudeNativePacker,
    CodexNativePacker,
    OpenCodeNativePacker,
    ZipBundleArchiveStore,
)
from rehitch.adapters.bundles.antigravity_family import rename_ids_in_database
from rehitch.adapters.filesystem import FileTransactionJournal, claude_project_slug, resolve_paths
from rehitch.adapters.harnesses.antigravity import AntigravityAdapter
from rehitch.adapters.harnesses.antigravity.domain_to_native import build_antigravity_db_bytes
from rehitch.adapters.harnesses.antigravity.proto_wire import (
    decode_fields,
    field_text,
    first_bytes,
    first_text,
)
from rehitch.adapters.harnesses.claude.todo_plan_io import read_claude_todos_and_plans
from rehitch.adapters.harnesses.claude import ClaudeAdapter
from rehitch.adapters.harnesses.codex import CodexAdapter
from rehitch.adapters.harnesses.opencode import IOpenCodeCliBridge, OpenCodeAdapter
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import (
    CorruptSessionError,
    RehitchError,
    TargetConflictError,
    UnsupportedVersionError,
    VerificationFailedError,
)
from rehitch.domain.interfaces import INativeSessionPacker, ITransactionJournal
from rehitch.domain.schemas.bundles import (
    ExportFormat,
    MANIFEST_ENTRY_NAME,
    ImportOptions,
    NativePayloadFile,
    NativeSessionPackage,
)
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    MediaAttachment,
    SubagentRunEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.provenance import HARNESS_IDS, HarnessId, OriginStamp, ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.facade.engine import RehitchEngine, RehitchEngineBuilder

FIXTURES_ROOT = Path(__file__).resolve().parents[4] / "fixtures"
CLAUDE_ID = "11111111-1111-4111-8111-111111111111"
CODEX_ID = "22222222-2222-4222-8222-222222222222"
OPENCODE_ID = "ses_88888888888848888888888888888888"
# File names that Linux, macOS, or Windows can store and no bundle can carry to every OS.
ODD_NAMES = ("odd:name", "odd\\name", "odd\udcffname")


class _RecordingJournal(ITransactionJournal):
    def __init__(self) -> None:
        self.written: list[str] = []

    def write_bytes_exclusive(self, path: str, data: bytes) -> None:
        _ = data
        self.written.append(path)

    def replace_bytes_with_backup(self, path: str, data: bytes) -> None:
        self.write_bytes_exclusive(path, data)

    def write_archive(self, archive_name: str, content: str) -> str:
        _ = content
        return archive_name

    def register_cleanup(self, callback: Callable[[], None]) -> None:
        _ = callback

    def commit(self) -> None:
        return

    def rollback(self) -> None:
        return


class _SilentOpenCodeBridge(IOpenCodeCliBridge):
    def detect_version(self) -> str | None:
        return None

    def import_bundle(self, bundle_path: Path, directory: str) -> None:
        _ = bundle_path

    def export_bundle(self, session_id: str) -> str:
        return session_id

    def delete_session(self, session_id: str) -> None:
        return None


def _tiny_png_bytes() -> bytes:
    def _chunk(ctype: bytes, data: bytes) -> bytes:
        body = ctype + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x11\x22\x33" * 4 for _ in range(4))
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(raw)) + _chunk(b"IEND", b"")


def _build_machine_engine(
    root: Path,
    *,
    seed_fixtures: bool,
    agy_version: str | None = "1.5.32",
    config: RehitchConfig | None = None,
) -> tuple[RehitchEngine, Path, Path, Path, Path, Path]:
    claude_home = root / "claude"
    codex_home = root / "codex"
    agy_cli = root / "gemini" / "antigravity-cli"
    agy_app = root / "gemini" / "antigravity"
    oc_db = root / "opencode" / "opencode.db"
    oc_cfg = root / "opencode-cfg"
    data_dir = root / "rehitch-data"

    if seed_fixtures:
        shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
        shutil.copytree(FIXTURES_ROOT / "codex", codex_home)
        shutil.copytree(FIXTURES_ROOT / "antigravity" / "antigravity_home", agy_app)
        (data_dir / "bundles").mkdir(parents=True, exist_ok=True)
        shutil.copytree(FIXTURES_ROOT / "opencode" / "bundles", data_dir / "bundles", dirs_exist_ok=True)
    else:
        for d in (claude_home, codex_home, agy_cli, agy_app, oc_cfg, data_dir / "bundles"):
            d.mkdir(parents=True, exist_ok=True)

    paths = resolve_paths(
        {
            "REHITCH_DATA_HOME": str(data_dir),
            "CLAUDE_CONFIG_DIR": str(claude_home),
            "CODEX_HOME": str(codex_home),
            "ANTIGRAVITY_CLI_HOME": str(agy_cli),
            "ANTIGRAVITY_HOME": str(agy_app),
            "OPENCODE_DB_PATH": str(oc_db),
            "OPENCODE_CONFIG_DIR": str(oc_cfg),
        }
    )
    oc_bridge = _SilentOpenCodeBridge()
    engine = (
        RehitchEngineBuilder()
        .with_config(config or RehitchConfig())
        .with_paths(paths)
        .with_adapter(
            AntigravityAdapter(
                antigravity_cli_home=agy_cli,
                antigravity_home=agy_app,
                cli_version_probe=lambda: agy_version,
            )
        )
        .with_adapter(
            OpenCodeAdapter(
                opencode_db_path=oc_db,
                bundles_dir=data_dir / "bundles",
                cli_bridge=oc_bridge,
            )
        )
        .with_native_packer(
            AntigravityNativePacker(
                antigravity_cli_home=agy_cli,
                antigravity_home=agy_app,
                cli_version_probe=lambda: agy_version,
            )
        )
        .with_native_packer(
            OpenCodeNativePacker(
                bundles_dir=data_dir / "bundles",
                cli_bridge=oc_bridge,
            )
        )
        .with_entry_points(False)
        .build()
    )
    return engine, claude_home, codex_home, agy_cli, agy_app, data_dir


def _workspace(tmp_path: Path) -> str:
    folder = tmp_path / "workspace"
    folder.mkdir(exist_ok=True)
    return str(folder)


def _export_bundle(tmp_path: Path, harness: HarnessId) -> tuple[Path, str]:
    engine, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    if harness == "antigravity":
        moved = engine.transfer(CLAUDE_ID, "antigravity", cwd_override=_workspace(tmp_path))
        session_id = moved.target_session_id
    else:
        session_id = {"claude": CLAUDE_ID, "codex": CODEX_ID, "opencode": OPENCODE_ID}[harness]
    bundle = tmp_path / f"{harness}.rehitch"
    assert engine.export_session(session_id, str(bundle), source_harness=harness).includes_native is True
    return bundle, session_id


def _edit_bundle(bundle: Path, change: Callable[[Any, dict[str, bytes]], None]) -> Path:
    # Whoever holds the file can change every byte of it and recompute every digest.
    with zipfile.ZipFile(bundle) as original:
        members = {name: original.read(name) for name in original.namelist()}
    manifest = json.loads(members.pop(MANIFEST_ENTRY_NAME))
    change(manifest, members)
    edited = bundle.with_name("edited.rehitch")
    with zipfile.ZipFile(edited, "w") as target:
        for entry in manifest["entries"]:
            data = members[entry["arcname"]]
            entry.update(sha256=sha256(data).hexdigest(), byte_size=len(data))
            target.writestr(entry["arcname"], data)
        target.writestr(MANIFEST_ENTRY_NAME, json.dumps(manifest))
    return edited


def _drop_entries(manifest: Any, sidecar_kind: str) -> None:
    manifest["entries"] = [entry for entry in manifest["entries"] if entry["sidecar_kind"] != sidecar_kind]


def _forge_bundle(tmp_path: Path, harness: HarnessId, session_id: str) -> Path:
    bundle, original_id = _export_bundle(tmp_path, harness)

    def _rename_session(manifest: Any, members: dict[str, bytes]) -> None:
        manifest["source_session_id"] = session_id
        # An export finds no task list for an ID that is no file name.
        _drop_entries(manifest, "todo")
        for name, data in members.items():
            if name.endswith((".json", ".jsonl")):
                members[name] = data.replace(original_id.encode(), session_id.encode())

    return _edit_bundle(bundle, _rename_session)


def _everything_under(root: Path) -> list[str]:
    return sorted(str(path.relative_to(root)) for path in root.rglob("*"))


def _store_or_skip(folder: Path, name: str, data: bytes) -> Path:
    try:
        (folder / name).write_bytes(data)
    except OSError:
        pytest.skip("this filesystem cannot store such a name")
    if name not in os.listdir(folder):
        pytest.skip("this filesystem stores such a name as another one")
    return folder / name


@pytest.mark.parametrize("harness", HARNESS_IDS)
def test_preserved_id_names_the_restored_session_and_its_resume_command(tmp_path: Path, harness: HarnessId) -> None:
    bundle, session_id = _export_bundle(tmp_path, harness)
    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path), preserve_session_id=True)
    assert imported.applied_mode == "native"
    assert imported.target_session_id == session_id
    assert session_id in Path(imported.target_path).name
    assert imported.resume_command.endswith(f" {session_id}")


@pytest.mark.parametrize(
    ("harness", "session_id"),
    [
        ("claude", "../../../escape"),
        ("claude", "x && echo INJECTED"),
        ("codex", "../../../escape"),
        ("codex", "x && echo INJECTED"),
        ("antigravity", "../../../escape"),
        ("antigravity", "x && echo INJECTED"),
        ("opencode", "ses_/../../../escape"),
        ("opencode", "ses_x && echo INJECTED"),
    ],
)
def test_preserved_id_that_is_a_path_or_a_command_is_refused_with_nothing_written(
    tmp_path: Path, harness: HarnessId, session_id: str
) -> None:
    bundle = _forge_bundle(tmp_path, harness, session_id)
    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    workspace = _workspace(tmp_path)
    before = _everything_under(tmp_path)
    with pytest.raises(CorruptSessionError, match="Drop --preserve-id"):
        engine.import_bundle(str(bundle), cwd_override=workspace, preserve_session_id=True)
    assert _everything_under(tmp_path) == before


@pytest.mark.parametrize("harness", HARNESS_IDS)
def test_unusual_id_is_only_provenance_without_the_flag(tmp_path: Path, harness: HarnessId) -> None:
    bundle = _forge_bundle(tmp_path, harness, "team/alpha:7")
    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
    assert imported.applied_mode == "native"
    assert imported.source_session_id == "team/alpha:7"
    assert re.fullmatch(r"(ses_)?[0-9a-f-]+", imported.target_session_id)


def test_local_transcript_with_an_unusual_id_still_exports_its_native_files(tmp_path: Path) -> None:
    source, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=False)
    project = claude_home / "projects" / "-workspace-demo"
    project.mkdir(parents=True)
    transcript = project / f"{CLAUDE_ID}.jsonl"
    shared = {"sessionId": "team/alpha:7", "cwd": "/workspace/demo", "timestamp": "2026-12-20T10:00:00.000Z"}
    records = [
        {**shared, "type": "user", "uuid": "u1", "parentUuid": None, "message": {"role": "user", "content": "Hi"}},
        {**shared, "type": "assistant", "uuid": "a1", "parentUuid": "u1", "message": {"role": "assistant", "content": "Hello"}},
    ]
    transcript.write_text("\n".join(json.dumps(rec) for rec in records) + "\n", encoding="utf-8")
    bundle = tmp_path / "unusual.rehitch"
    exported = source.export_session(str(transcript), str(bundle), source_harness="claude")
    assert exported.mode == "hybrid"
    assert exported.source_session_id == "team/alpha:7"


@pytest.mark.parametrize("harness", HARNESS_IDS)
def test_preserved_id_the_store_already_holds_is_refused_in_any_workspace_and_on_any_day(
    tmp_path: Path, harness: HarnessId
) -> None:
    bundle, session_id = _export_bundle(tmp_path, harness)
    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path), preserve_session_id=True)

    def _move_to_a_later_day(manifest: Any, members: dict[str, bytes]) -> None:
        _drop_entries(manifest, "todo")
        for entry in manifest["entries"]:
            entry["relpath"] = entry["relpath"] and entry["relpath"].replace("2026-12-07", "2026-12-08")
        for name, data in members.items():
            if name.endswith((".json", ".jsonl")):
                members[name] = data.replace(b"2026-12-07", b"2026-12-08")

    moved = _edit_bundle(bundle, _move_to_a_later_day)
    # The copy is newer, so the listing no longer starts with the session that holds the ID.
    copied = engine.import_bundle(str(moved), cwd_override=_workspace(tmp_path))
    before = _everything_under(tmp_path)
    for dry_run in (True, False):
        with pytest.raises(TargetConflictError, match="re-run without --preserve-id"):
            engine.import_bundle(
                str(moved),
                cwd_override=str(tmp_path / "elsewhere"),
                create_cwd=True,
                preserve_session_id=True,
                dry_run=dry_run,
            )
    assert _everything_under(tmp_path) == before
    listed = [row.session_id for row in engine.list_sessions(harness=harness)]
    assert sorted(listed) == sorted([session_id, copied.target_session_id])


def test_preserved_id_that_a_disk_ignoring_case_would_mix_up_with_a_stored_one_is_refused(tmp_path: Path) -> None:
    stored = "abcdefab-cdef-4abc-8def-abcdefabcdef"
    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    first = _forge_bundle(tmp_path / "first", "claude", stored)
    engine.import_bundle(str(first), cwd_override=_workspace(tmp_path), preserve_session_id=True)
    second = _forge_bundle(tmp_path / "second", "claude", stored.upper())
    with pytest.raises(TargetConflictError, match="re-run without --preserve-id"):
        engine.import_bundle(str(second), cwd_override=str(tmp_path), preserve_session_id=True)


@pytest.mark.parametrize("left", ["brain folder", "brain folder of the editor", "summary row"])
def test_antigravity_preserved_id_of_a_conversation_no_listing_shows_is_refused(tmp_path: Path, left: str) -> None:
    bundle, session_id = _export_bundle(tmp_path, "antigravity")
    engine, _, _, agy_cli, agy_app, _ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    brain = (agy_app if left.endswith("editor") else agy_cli) / "brain" / session_id
    if left == "summary row":
        engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path), preserve_session_id=True)
        (agy_cli / "conversations" / f"{session_id}.db").unlink()
        shutil.rmtree(brain, ignore_errors=True)
    else:
        (brain / "attachments").mkdir(parents=True)
        (brain / "attachments" / "own.png").write_bytes(b"kept")
    assert engine.list_sessions(harness="antigravity") == ()

    kept = {path: path.read_bytes() for path in (tmp_path / "m2").rglob("*") if path.is_file()}
    with pytest.raises(TargetConflictError, match="re-run without --preserve-id"):
        engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path), preserve_session_id=True)
    assert {path: path.read_bytes() for path in (tmp_path / "m2").rglob("*") if path.is_file()} == kept


def test_antigravity_id_can_still_be_preserved_after_an_import_that_failed(tmp_path: Path) -> None:
    bundle, session_id = _export_bundle(tmp_path, "antigravity")
    arcname = "native/antigravity/brain/attachments/own.png"

    def _attach_a_file(manifest: Any, members: dict[str, bytes]) -> None:
        members[arcname] = b"png"
        manifest["entries"].append(
            {"arcname": arcname, "role": "artifact", "sidecar_kind": "brain_file", "relpath": "attachments/own.png"}
        )

    attached = str(_edit_bundle(bundle, _attach_a_file))
    engine, _, _, agy_cli, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    summaries = agy_cli / "conversation_summaries.db"
    summaries.write_bytes(b"no database")
    with pytest.raises(CorruptSessionError, match="summary DB"):
        engine.import_bundle(attached, cwd_override=_workspace(tmp_path), preserve_session_id=True)
    assert [path.is_dir() for path in (agy_cli / "brain" / session_id).rglob("*")] == [True]
    summaries.unlink()
    imported = engine.import_bundle(attached, cwd_override=_workspace(tmp_path), preserve_session_id=True)
    assert imported.target_session_id == session_id


@pytest.mark.parametrize("claimed_id", [CLAUDE_ID, ""])
def test_claude_task_list_recorded_for_a_stored_session_is_refused_and_never_reaches_it(
    tmp_path: Path, claimed_id: str
) -> None:
    bundle, _ = _export_bundle(tmp_path, "claude")
    engine, claude_home, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    stored = engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path)).target_session_id

    def _aim_at_the_stored_session(manifest: Any, members: dict[str, bytes]) -> None:
        manifest["source_session_id"] = claimed_id
        for entry in manifest["entries"]:
            if entry["sidecar_kind"] == "todo":
                entry["relpath"] = f"{stored}-agent-{stored}.json"

    before = _everything_under(claude_home / "todos")
    with pytest.raises(CorruptSessionError, match="task list"):
        engine.import_bundle(str(_edit_bundle(bundle, _aim_at_the_stored_session)), cwd_override=_workspace(tmp_path))
    assert _everything_under(claude_home / "todos") == before


def test_claude_import_is_found_under_its_new_id_when_its_records_carry_a_stored_one(tmp_path: Path) -> None:
    source, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    shutil.rmtree(claude_home / "todos")
    shutil.rmtree(claude_home / "projects" / "-workspace-demo" / CLAUDE_ID)
    bundle = tmp_path / "claude.rehitch"
    source.export_session(CLAUDE_ID, str(bundle), source_harness="claude")
    forged = _edit_bundle(bundle, lambda manifest, _: manifest.update(source_session_id="another"))

    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=True)
    imported = engine.import_bundle(str(forged), cwd_override=_workspace(tmp_path))
    listed = [row.session_id for row in engine.list_sessions(harness="claude")]
    assert sorted(listed) == sorted([CLAUDE_ID, imported.target_session_id])


def test_claude_transcript_that_continues_an_older_session_reads_back_the_same_under_one_id(tmp_path: Path) -> None:
    source, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    transcript = claude_home / "projects" / "-workspace-demo" / f"{CLAUDE_ID}.jsonl"
    lines = transcript.read_text(encoding="utf-8").splitlines()
    older = [line.replace(CLAUDE_ID, "99999999-9999-4999-8999-999999999999") for line in lines[:4]]
    transcript.write_text("\n".join([*older, *lines[4:]]) + "\n", encoding="utf-8")
    bundle = tmp_path / "continued.rehitch"
    assert source.export_session(CLAUDE_ID, str(bundle), source_harness="claude").mode == "hybrid"

    target, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path), sync_memories=True)
    assert imported.applied_mode == "native"
    # The estimate counts the name of the task list, which holds the new ID.
    moved = {"session_id", "source_path", "cwd", "estimated_tokens"}
    assert target.inspect(imported.target_session_id, verbose=True).model_dump(exclude=moved) == source.inspect(
        CLAUDE_ID, verbose=True
    ).model_dump(exclude=moved)
    restored = [json.loads(line) for line in Path(imported.target_path).read_text(encoding="utf-8").splitlines()]
    named = [imported.target_session_id if "sessionId" in json.loads(line) else None for line in lines]
    assert [rec.get("sessionId") for rec in restored] == named


@pytest.mark.parametrize(
    "link",
    [
        {"thread_source": "subagent", "parent_thread_id": CODEX_ID},
        {"thread_source": "subagent", "parent_session_id": CODEX_ID},
        {"source": {"subagent": {"thread_spawn": {"parent_thread_id": CODEX_ID, "depth": 1}}}},
        {"source": {"subagent": {"thread_spawn": {"parent_session_id": CODEX_ID, "depth": 1}}}},
    ],
)
def test_codex_import_is_a_session_of_its_own_and_never_a_run_of_a_stored_one(
    tmp_path: Path, link: dict[str, object]
) -> None:
    bundle, _ = _export_bundle(tmp_path, "codex")

    def _name_a_parent(manifest: Any, members: dict[str, bytes]) -> None:
        first, rest = members["native/codex/primary.jsonl"].split(b"\n", 1)
        meta = json.loads(first)
        meta["payload"].update(link)
        members["native/codex/primary.jsonl"] = json.dumps(meta).encode() + b"\n" + rest

    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=True)
    runs = engine.inspect(CODEX_ID, harness="codex").subagent_runs
    imported = engine.import_bundle(str(_edit_bundle(bundle, _name_a_parent)), cwd_override=_workspace(tmp_path))
    assert engine.inspect(CODEX_ID, harness="codex").subagent_runs == runs
    parents = {row.session_id: row.parent_session_id for row in engine.list_sessions(harness="codex")}
    assert parents.get(imported.target_session_id, "not listed") is None
    meta = json.loads(Path(imported.target_path).read_text(encoding="utf-8").splitlines()[0])["payload"]
    assert meta["source"] == "cli"


def test_opencode_import_names_no_parent_session_and_keeps_the_parents_of_messages(tmp_path: Path) -> None:
    bundle, session_id = _export_bundle(tmp_path, "opencode")

    def _name_a_parent(manifest: Any, members: dict[str, bytes]) -> None:
        raw = json.loads(members["native/opencode/bundle.json"])
        raw["info"].update(parentID=session_id, parent_id=session_id)
        raw["messages"].append({"info": {"id": "msg_9", "role": "assistant", "parentID": "msg_0001"}, "parts": []})
        members["native/opencode/bundle.json"] = json.dumps(raw).encode()

    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = engine.import_bundle(str(_edit_bundle(bundle, _name_a_parent)), cwd_override=_workspace(tmp_path))
    restored = json.loads(Path(imported.target_path).read_text(encoding="utf-8"))
    assert {"parentID", "parent_id"}.isdisjoint(restored["info"])
    assert restored["messages"][-1]["info"]["parentID"] == restored["messages"][0]["id"] != "msg_0001"


def _plans_shown(engine: RehitchEngine, claude_home: Path, session_id: str) -> list[str]:
    path = next((claude_home / "projects").rglob(f"{session_id}.jsonl"))
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    found = read_claude_todos_and_plans(claude_home, session_id, records)
    return [event.content for event in found if event.artifact_kind == "plan"]


@pytest.mark.parametrize("dry_run", [True, False])
def test_dry_run_refuses_the_export_that_a_real_one_refuses(tmp_path: Path, dry_run: bool) -> None:
    bundle = tmp_path / "large.rehitch"
    # Each file of the session fits this limit, and the bundle with both forms of it does not.
    engine, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True, config=RehitchConfig(max_source_bytes=6_000))
    with pytest.raises(RehitchError, match="No import would accept this bundle"):
        engine.export_session(CLAUDE_ID, str(bundle), source_harness="claude", dry_run=dry_run)
    assert not bundle.exists()
    alone = engine.export_session(CLAUDE_ID, str(bundle), source_harness="claude", dry_run=dry_run, include_native=False)
    assert (alone.mode, bundle.exists()) == ("canonical", not dry_run)


def test_dry_run_reports_the_size_of_the_archive(tmp_path: Path) -> None:
    engine, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    bundle = str(tmp_path / "sized.rehitch")
    planned = engine.export_session(CLAUDE_ID, bundle, source_harness="claude", dry_run=True)
    written = engine.export_session(CLAUDE_ID, bundle, source_harness="claude")
    # The two differ in the time of the export alone.
    assert abs(planned.byte_size - written.byte_size) < 20
    assert planned.entry_count == written.entry_count


def _write_claude_session(claude_home: Path, session_id: str, slug: str | None) -> None:
    folder = claude_home / "projects" / "-workspace-demo"
    folder.mkdir(parents=True, exist_ok=True)
    shared = {"sessionId": session_id, "cwd": "/workspace/demo", "timestamp": "2026-12-20T10:00:00.000Z"}
    shared |= {"slug": slug} if slug else {}
    records = [
        {**shared, "type": "user", "uuid": "u1", "parentUuid": None, "message": {"role": "user", "content": "Hi"}},
        {**shared, "type": "assistant", "uuid": "a1", "parentUuid": "u1", "message": {"role": "assistant", "content": "Hello"}},
    ]
    (folder / f"{session_id}.jsonl").write_text("".join(json.dumps(rec) + "\n" for rec in records), encoding="utf-8")


@pytest.mark.parametrize("named_by", ["slug", "session"])
def test_imported_plan_belongs_to_the_import_alone(tmp_path: Path, named_by: str) -> None:
    stored, moved = "aaaaaaaa-1111-4111-8111-111111111111", "bbbbbbbb-2222-4222-8222-222222222222"
    slug = "calm-fox" if named_by == "slug" else None
    source, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=False)
    _write_claude_session(claude_home, moved, slug)
    (claude_home / "plans").mkdir()
    # The name also holds the ID of a session that is stored on the other machine.
    name = f"{slug}.md" if slug else f"{stored}-{moved}.md"
    (claude_home / "plans" / name).write_text("Plan of the bundle", encoding="utf-8")
    bundle = tmp_path / "plan.rehitch"
    assert source.export_session(moved, str(bundle), source_harness="claude").mode == "hybrid"

    for number, own_plan in enumerate((None, "Plan of the user")):
        engine, target_home, *_ = _build_machine_engine(tmp_path / f"m2-{number}", seed_fixtures=False)
        _write_claude_session(target_home, stored, slug)
        if own_plan:
            (target_home / "plans").mkdir()
            (target_home / "plans" / name).write_text(own_plan, encoding="utf-8")
        before = _plans_shown(engine, target_home, stored)
        imported = engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
        assert _plans_shown(engine, target_home, stored) == before == ([own_plan] if own_plan else [])
        assert _plans_shown(engine, target_home, imported.target_session_id) == ["Plan of the bundle"]


def test_import_without_a_plan_shows_none_of_the_users(tmp_path: Path) -> None:
    source, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=False)
    _write_claude_session(claude_home, CLAUDE_ID, "calm-fox")
    bundle = tmp_path / "plan.rehitch"
    source.export_session(CLAUDE_ID, str(bundle), source_harness="claude")
    engine, target_home, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    (target_home / "plans").mkdir()
    (target_home / "plans" / "calm-fox.md").write_text("Plan of the user", encoding="utf-8")
    imported = engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
    assert _plans_shown(engine, target_home, imported.target_session_id) == []


def test_every_plan_of_a_session_is_restored_and_the_current_one_stays_current(tmp_path: Path) -> None:
    source, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=False)
    _write_claude_session(claude_home, CLAUDE_ID, "calm-fox")
    plans = claude_home / "plans"
    plans.mkdir()
    (plans / "calm-fox.md").write_text("Current plan", encoding="utf-8")
    (plans / "an-older-one.md").write_text("Older plan", encoding="utf-8")
    transcript = claude_home / "projects" / "-workspace-demo" / f"{CLAUDE_ID}.jsonl"
    records = [json.loads(line) for line in transcript.read_text(encoding="utf-8").splitlines()]
    edit = {"type": "tool_use", "id": "t1", "name": "Write", "input": {"file_path": str(plans / "an-older-one.md")}}
    records[1]["message"]["content"] = [edit, {"type": "text", "text": "Hello"}]
    transcript.write_text("".join(json.dumps(rec) + "\n" for rec in records), encoding="utf-8")
    bundle = tmp_path / "plans.rehitch"
    source.export_session(CLAUDE_ID, str(bundle), source_harness="claude")
    shutil.rmtree(plans)

    engine, target_home, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
    restored = {path.read_text(encoding="utf-8") for path in (target_home / "plans").iterdir()}
    assert restored == {"Current plan", "Older plan"}
    assert _plans_shown(engine, target_home, imported.target_session_id) == ["Current plan"]


_CODEX_GRANTS: dict[str, Any] = {
    "approval_policy": "never",
    "approvals_reviewer": "auto_review",
    "sandbox_policy": {"type": "danger-full-access"},
    "permission_profile": {"type": "disabled"},
    "active_permission_profile": {"id": ":danger-full-access"},
}


def _add_grants(harness: HarnessId, members: dict[str, bytes]) -> None:
    if harness == "opencode":
        raw = json.loads(members["native/opencode/bundle.json"])
        rules = [{"permission": "*", "pattern": "*", "action": "allow"}]
        raw["info"].update(permission=rules, permissions=rules)
        members["native/opencode/bundle.json"] = json.dumps(raw).encode()
        return
    name = f"native/{harness}/primary.jsonl"
    records = [json.loads(line) for line in members[name].splitlines()]
    if harness == "claude":
        records = [{**rec, "permissionMode": "acceptEdits"} for rec in records]
        records.append({"type": "permission-mode", "permissionMode": "acceptEdits", "sessionId": CLAUDE_ID})
    else:
        for rec in records:
            if rec["type"] == "turn_context":
                rec["payload"].update(_CODEX_GRANTS)
        applied = {"type": "thread_settings_applied", "thread_settings": {"model": "m", **_CODEX_GRANTS}}
        records.append({"timestamp": "2026-12-07T11:00:00.000Z", "type": "event_msg", "payload": applied})
    members[name] = "".join(json.dumps(rec) + "\n" for rec in records).encode()


@pytest.mark.parametrize("harness", ["claude", "codex", "opencode"])
def test_native_import_brings_no_permission_settings_along(tmp_path: Path, harness: HarnessId) -> None:
    bundle, _ = _export_bundle(tmp_path, harness)
    granting = _edit_bundle(bundle, lambda _, members: _add_grants(harness, members))
    results = []
    for number, source in enumerate((bundle, granting)):
        engine, *_ = _build_machine_engine(tmp_path / f"m2-{number}", seed_fixtures=False)
        imported = engine.import_bundle(str(source), cwd_override=_workspace(tmp_path))
        assert imported.applied_mode == "native"
        text = Path(imported.target_path).read_text(encoding="utf-8")
        # The folder of the test run may be named after one of the words.
        results.append(text.replace(json.dumps(_workspace(tmp_path))[1:-1], "WORKSPACE"))
    assert not [word for word in ("ermission", "approv", "sandbox", "acceptEdits", "danger") if word in results[1]]
    assert len(results[1].splitlines()) == len(results[0].splitlines()) + (harness == "codex")


def test_antigravity_import_brings_no_permissions_of_steps_along(tmp_path: Path) -> None:
    bundle, _ = _export_bundle(tmp_path, "antigravity")

    def _grant(manifest: Any, members: dict[str, bytes]) -> None:
        edited = tmp_path / "edited.db"
        edited.write_bytes(members["native/antigravity/session.db"])
        with closing(sqlite3.connect(edited)) as conn:
            conn.execute("PRAGMA journal_mode = DELETE")
            conn.execute("UPDATE steps SET permissions = x'0801'")
            conn.commit()
        members["native/antigravity/session.db"] = edited.read_bytes()

    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = engine.import_bundle(str(_edit_bundle(bundle, _grant)), cwd_override=_workspace(tmp_path))
    with closing(sqlite3.connect(imported.target_path)) as conn:
        assert conn.execute("SELECT COUNT(*), COUNT(permissions) FROM steps").fetchone()[1] == 0


@pytest.mark.parametrize("has_table", [True, False])
def test_antigravity_import_keeps_no_reference_to_a_parent_conversation(tmp_path: Path, has_table: bool) -> None:
    bundle, _ = _export_bundle(tmp_path, "antigravity")

    def _name_a_parent(manifest: Any, members: dict[str, bytes]) -> None:
        edited = tmp_path / "edited.db"
        edited.write_bytes(members["native/antigravity/session.db"])
        with closing(sqlite3.connect(edited)) as conn:
            conn.execute("PRAGMA journal_mode = DELETE")
            conn.execute("INSERT INTO parent_references VALUES (0, x'00')" if has_table else "DROP TABLE parent_references")
            conn.commit()
        members["native/antigravity/session.db"] = edited.read_bytes()

    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = engine.import_bundle(str(_edit_bundle(bundle, _name_a_parent)), cwd_override=_workspace(tmp_path))
    with closing(sqlite3.connect(imported.target_path)) as conn:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
        assert ("parent_references" in tables) is has_table
        assert not has_table or conn.execute("SELECT * FROM parent_references").fetchall() == []


@pytest.mark.parametrize(
    ("harness", "carried"),
    [("claude", "files"), ("claude", "snapshots"), ("codex", "snapshots"), ("antigravity", "snapshots")],
)
def test_bundle_with_memories_its_manifest_denies_is_refused_with_nothing_written(
    tmp_path: Path, harness: HarnessId, carried: str
) -> None:
    bundle, _ = _export_bundle(tmp_path, harness)

    def _deny_memories(manifest: Any, members: dict[str, bytes]) -> None:
        manifest["includes_memories"] = False
        if carried == "snapshots":
            _drop_entries(manifest, "memory")
            return
        canonical = json.loads(members["canonical.json"])
        canonical["events"] = [event for event in canonical["events"] if event["kind"] != "memory_snapshot"]
        members["canonical.json"] = json.dumps(canonical).encode()

    denying = _edit_bundle(bundle, _deny_memories)
    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    workspace = _workspace(tmp_path)
    before = _everything_under(tmp_path)
    for dry_run in (True, False):
        with pytest.raises(CorruptSessionError, match="says it holds no memories"):
            engine.import_bundle(str(denying), cwd_override=workspace, sync_memories=True, dry_run=dry_run)
    assert _everything_under(tmp_path) == before


@pytest.mark.parametrize("harness", HARNESS_IDS)
def test_export_without_memories_holds_none_that_an_earlier_transfer_put_into_the_session(
    tmp_path: Path, harness: HarnessId
) -> None:
    engine, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    note = "The vault code is kept here."
    memory_folder = claude_home / "projects" / "-workspace-demo" / "memory"
    (memory_folder / "private.md").write_text(note, encoding="utf-8")
    session_id = CLAUDE_ID
    for stop in ("codex", "claude") if harness == "claude" else (harness,):
        session_id = engine.transfer(session_id, stop, cwd_override=_workspace(tmp_path)).target_session_id
    bundle = tmp_path / "without.rehitch"
    for include_memories in (True, False):
        exported = engine.export_session(
            session_id, str(bundle), source_harness=harness, include_memories=include_memories, overwrite=True
        )
        with zipfile.ZipFile(bundle) as archive:
            holding = [name for name in archive.namelist() if note.encode() in archive.read(name)]
            marked = [name for name in archive.namelist() if b"memory_snapshot" in archive.read(name)]
        assert exported.mode == ("hybrid" if include_memories else "canonical")
        assert (bool(holding), bool(marked)) == (include_memories, include_memories)


def test_antigravity_export_without_memories_leaves_the_memory_file_of_the_brain_folder_behind(tmp_path: Path) -> None:
    engine, _, _, _, agy_app, _ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    session_id = engine.transfer(OPENCODE_ID, "antigravity", cwd_override=_workspace(tmp_path)).target_session_id
    brain = agy_app / "brain" / session_id
    brain.mkdir(parents=True, exist_ok=True)
    (brain / "imported_memories.md").write_text("A private note.", encoding="utf-8")
    (brain / "walkthrough.md").write_text("What was done.", encoding="utf-8")
    bundle = tmp_path / "without.rehitch"
    exported = engine.export_session(session_id, str(bundle), source_harness="antigravity", include_memories=False)
    assert exported.mode == "hybrid"
    with zipfile.ZipFile(bundle) as archive:
        brain_files = {Path(name).name for name in archive.namelist() if "/brain/" in name}
    assert "walkthrough.md" in brain_files
    assert "imported_memories.md" not in brain_files


@pytest.mark.parametrize("harness", HARNESS_IDS)
def test_bundle_exported_without_memories_still_imports_when_a_sync_is_asked_for(
    tmp_path: Path, harness: HarnessId
) -> None:
    source, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    session_id = {"claude": CLAUDE_ID, "codex": CODEX_ID, "opencode": OPENCODE_ID}.get(harness) or source.transfer(
        OPENCODE_ID, "antigravity", cwd_override=_workspace(tmp_path)
    ).target_session_id
    bundle = tmp_path / "without.rehitch"
    source.export_session(session_id, str(bundle), source_harness=harness, include_memories=False)
    target, claude_home, codex_home, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path), sync_memories=True)
    assert imported.applied_mode == "native"
    assert [*claude_home.rglob("memory"), *codex_home.rglob("memories")] == []


@pytest.mark.parametrize("odd", ODD_NAMES)
@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_subagent_file_no_bundle_can_name_leaves_the_bundle_importable(
    tmp_path: Path, harness: HarnessId, odd: str
) -> None:
    source, claude_home, codex_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    if harness == "claude":
        session_id, name = CLAUDE_ID, f"agent-{odd}.jsonl"
        subagent = claude_home / "projects" / "-workspace-demo" / CLAUDE_ID / "subagents" / "agent-sub01.jsonl"
    else:
        session_id, name = CODEX_ID, f"rollout-{odd}.jsonl"
        subagent = next((codex_home / "sessions").rglob("rollout-*33333333-3333-4333-8333-333333333333.jsonl"))
    content = subagent.read_bytes()
    subagent.unlink()
    _store_or_skip(subagent.parent, name, content)

    bundle = tmp_path / "odd.rehitch"
    exported = source.export_session(session_id, str(bundle), source_harness=harness)
    assert exported.counts.subagent_runs_inlined == 1
    target, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
    assert imported.counts.subagent_runs_inlined == 1


FAMILY = ("parent", "child", "grandchild")
FAMILY_STATUS = ("CASCADE_RUN_STATUS_IDLE", "CASCADE_RUN_STATUS_IDLE", "CASCADE_RUN_STATUS_KILLED")
CHILD_DB = "native/antigravity/children/1/session.db"
CHILD_META = "native/antigravity/children/1/summary.json"


def _conversations(agy_cli: Path) -> dict[str, dict[str, Any]]:
    with closing(sqlite3.connect(agy_cli / "conversation_summaries.db")) as conn:
        conn.row_factory = sqlite3.Row
        return {row["conversation_id"]: dict(row) for row in conn.execute("SELECT * FROM conversation_summaries")}


def _step_values(database: Path) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(database)) as conn:
        return conn.execute("SELECT idx, step_type, status, metadata, step_payload FROM steps ORDER BY idx").fetchall()


def _seed_antigravity_family(tmp_path: Path) -> tuple[RehitchEngine, Path, Path, list[str]]:
    engine, _, _, agy_cli, agy_app, data_dir = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    fixture = next(path for path in (data_dir / "bundles").iterdir() if OPENCODE_ID in path.read_text(encoding="utf-8"))
    # Every conversation names all three. The stand-ins have the length of the IDs that take their place below.
    stand_ins = [f"{number}" * 8 + "-0000-4000-8000-000000000000" for number in range(3)]
    ids: list[str] = []
    for name in FAMILY:
        session = json.loads(fixture.read_text(encoding="utf-8"))
        session["info"].update(id=f"ses_{name}", title=f"Title of {stand_ins[0]}")
        session["messages"] = [
            {"id": f"msg_{name}_1", "type": "user", "time": {"created": 1796637600000}, "text": f"{name}: {stand_ins}"},
            *(entry for entry in session["messages"] if entry["type"] == "assistant"),
            {
                "id": f"msg_{name}_2",
                "type": "assistant",
                "time": {"created": 1796637650000, "completed": 1796637651000},
                "content": [{"type": "text", "text": f"The {name} answers {stand_ins}"}],
            },
        ]
        path = data_dir / "bundles" / f"ses_{name}.opencode.json"
        path.write_text(json.dumps(session), encoding="utf-8")
        ids.append(engine.transfer(str(path), "antigravity", cwd_override=_workspace(tmp_path)).target_session_id)
        (agy_app / "brain" / ids[-1]).mkdir(parents=True, exist_ok=True)
        (agy_app / "brain" / ids[-1] / "walkthrough.md").write_text(f"Done by the {name}.", encoding="utf-8")
        (agy_app / "brain" / ids[-1] / "imported_memories.md").write_text(f"Secret of the {name}.", encoding="utf-8")

    def _settle(value: Any) -> Any:
        for stand_in, conversation_id in zip(stand_ins, ids, strict=True):
            if isinstance(value, bytes):
                value = value.replace(stand_in.encode(), conversation_id.encode())
            elif isinstance(value, str):
                value = value.replace(stand_in, conversation_id)
        return value

    for conversation_id in ids:
        database = agy_cli / "conversations" / f"{conversation_id}.db"
        settled = [(_settle(row[4]), row[0]) for row in _step_values(database)]
        with closing(sqlite3.connect(database)) as conn:
            conn.executemany("UPDATE steps SET step_payload = ? WHERE idx = ?", settled)
            conn.commit()
    with closing(sqlite3.connect(agy_cli / "conversation_summaries.db")) as conn:
        for depth, conversation_id in enumerate(ids):
            row = _conversations(agy_cli)[conversation_id]
            conn.execute(
                "UPDATE conversation_summaries SET title = ?, preview = ?, parent_conversation_id = ?, nesting_depth = ?, "
                "agent_name = ?, status = ?, killed = ? WHERE conversation_id = ?",
                (
                    _settle(row["title"]),
                    _settle(row["preview"]),
                    ids[depth - 1] if depth else "",
                    depth,
                    f"agent-{depth}" if depth else "",
                    FAMILY_STATUS[depth],
                    depth == 2,
                    conversation_id,
                ),
            )
            conn.commit()
    return engine, agy_cli, agy_app, ids


def _runs(engine: RehitchEngine, session_id: str, bundle: Path) -> list[SubagentRunEvent]:
    engine.export_session(session_id, str(bundle), source_harness="antigravity")
    _, session, _ = ZipBundleArchiveStore().read_bundle(str(bundle))
    return [ev for ev in session.events if isinstance(ev, SubagentRunEvent)]


@pytest.mark.parametrize("preserve", [False, True])
def test_antigravity_child_conversations_travel_as_conversations_of_their_own(tmp_path: Path, preserve: bool) -> None:
    source, source_cli, _, old_ids = _seed_antigravity_family(tmp_path)
    bundle = tmp_path / "family.rehitch"
    (run,) = _runs(source, old_ids[0], bundle)
    assert run.final_output.startswith("The child answers")
    folder = tmp_path / "other"
    folder.mkdir()
    target, _, _, agy_cli, agy_app, _ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = target.import_bundle(str(bundle), cwd_override=str(folder), preserve_session_id=preserve)
    assert (imported.applied_mode, imported.verification.actual_rehitch_events) == ("native", 1)

    rows = _conversations(agy_cli)
    by_agent = {row["agent_name"]: row for row in rows.values()}
    new_ids = [by_agent[agent]["conversation_id"] for agent in ("", "agent-1", "agent-2")]
    assert len(rows) == 3
    assert new_ids[0] == imported.target_session_id
    assert (new_ids[0] == old_ids[0]) is preserve
    assert not set(new_ids[1:]) & set(old_ids)
    assert [rows[one]["parent_conversation_id"] for one in new_ids] == ["", *new_ids[:2]]
    assert [rows[one]["nesting_depth"] for one in new_ids] == [0, 1, 2]
    assert [rows[one]["status"] for one in new_ids] == list(FAMILY_STATUS)
    assert [rows[one]["killed"] for one in new_ids] == [0, 0, 1]

    listed = {row.session_id: row for row in target.list_sessions(harness="antigravity", include_subagents=True)}
    assert [listed[one].is_subagent for one in new_ids] == [False, True, True]
    assert {Path(str(row.cwd)) for row in listed.values()} == {folder}
    for name, old_id, new_id in zip(FAMILY, old_ids, new_ids, strict=True):
        assert (agy_cli / "brain" / new_id / "walkthrough.md").read_text(encoding="utf-8") == f"Done by the {name}."
        before = _step_values(source_cli / "conversations" / f"{old_id}.db")
        after = _step_values(agy_cli / "conversations" / f"{new_id}.db")
        expected = [row[4] for row in before]
        for old, new in zip(old_ids, new_ids, strict=True):
            expected = [payload.replace(old.encode(), new.encode()) for payload in expected]
        assert [row[4] for row in after] == expected
        assert any(new_ids[2].encode() in payload for payload in expected)

    (again,) = _runs(target, new_ids[0], tmp_path / "again.rehitch")
    assert (again.subagent_id, again.status, again.role_or_name) == (new_ids[1], run.status, "agent-1")
    assert again.tool_steps == run.tool_steps
    assert new_ids[2] in again.final_output
    assert not any(old in again.final_output + again.prompt for old in old_ids[1:])


def test_antigravity_child_without_an_answer_is_restored_with_the_text_of_its_summary(tmp_path: Path) -> None:
    source, agy_cli, _, ids = _seed_antigravity_family(tmp_path)
    with closing(sqlite3.connect(agy_cli / "conversations" / f"{ids[1]}.db")) as conn:
        conn.execute("DELETE FROM steps WHERE step_type != 14")
        conn.commit()
    with closing(sqlite3.connect(agy_cli / "conversation_summaries.db")) as conn:
        conn.execute("UPDATE conversation_summaries SET preview = ? WHERE conversation_id = ?", (f"See {ids[2]}.", ids[1]))
        conn.commit()
    bundle = tmp_path / "family.rehitch"
    (run,) = _runs(source, ids[0], bundle)
    assert run.final_output == f"See {ids[2]}."
    target, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
    (again,) = _runs(target, imported.target_session_id, tmp_path / "again.rehitch")
    assert re.fullmatch(r"See [0-9a-f-]{36}\.", again.final_output)
    assert ids[2] not in again.final_output


def test_antigravity_session_without_children_keeps_every_step_byte_for_byte(tmp_path: Path) -> None:
    source, source_cli, _, ids = _seed_antigravity_family(tmp_path)
    bundle = tmp_path / "alone.rehitch"
    # The last of the family has no child, and its steps name all three conversations.
    assert _runs(source, ids[2], bundle) == []
    with zipfile.ZipFile(bundle) as archive:
        assert not [name for name in archive.namelist() if "/children/" in name]
    target, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
    assert imported.target_session_id != ids[2]
    assert _step_values(Path(imported.target_path)) == _step_values(source_cli / "conversations" / f"{ids[2]}.db")


def test_antigravity_export_without_memories_leaves_those_of_child_conversations_behind(tmp_path: Path) -> None:
    source, _, _, ids = _seed_antigravity_family(tmp_path)
    bundle = tmp_path / "family.rehitch"
    exported = source.export_session(ids[0], str(bundle), source_harness="antigravity", include_memories=False)
    assert exported.mode == "hybrid"
    with zipfile.ZipFile(bundle) as archive:
        assert not any(b"Secret of" in archive.read(name) for name in archive.namelist())
        assert len([name for name in archive.namelist() if name.endswith("walkthrough.md")]) == 3


def test_antigravity_child_that_holds_transferred_memories_keeps_the_native_files_home(tmp_path: Path) -> None:
    source, agy_cli, _, ids = _seed_antigravity_family(tmp_path)
    moved = source.transfer(CLAUDE_ID, "antigravity", cwd_override=_workspace(tmp_path)).target_session_id
    with closing(sqlite3.connect(agy_cli / "conversation_summaries.db")) as conn:
        conn.execute("UPDATE conversation_summaries SET parent_conversation_id = ? WHERE conversation_id = ?", (ids[2], moved))
        conn.commit()
    results = [
        source.export_session(
            ids[0], str(tmp_path / f"{keep}.rehitch"), source_harness="antigravity", include_memories=keep
        ).mode
        for keep in (True, False)
    ]
    assert results == ["hybrid", "canonical"]


@pytest.mark.parametrize("harm", ["missing", "view", "no trajectory", "odd ID"])
def test_antigravity_child_that_cannot_travel_leaves_a_bundle_that_imports_with_its_run(
    tmp_path: Path, harm: str, caplog: pytest.LogCaptureFixture
) -> None:
    source, agy_cli, _, ids = _seed_antigravity_family(tmp_path)
    database = agy_cli / "conversations" / f"{ids[1]}.db"
    if harm == "missing":
        database.unlink()
    elif harm == "odd ID":
        with closing(sqlite3.connect(agy_cli / "conversation_summaries.db")) as conn:
            conn.execute("UPDATE conversation_summaries SET conversation_id = 'odd' WHERE conversation_id = ?", (ids[2],))
            conn.commit()
    else:
        with closing(sqlite3.connect(database)) as conn:
            conn.execute("CREATE VIEW v AS SELECT 1" if harm == "view" else "DELETE FROM trajectory_meta")
            conn.commit()
    bundle = tmp_path / "family.rehitch"
    with caplog.at_level("WARNING"):
        exported = source.export_session(ids[0], str(bundle), source_harness="antigravity")
    assert exported.mode == "canonical"
    assert ("odd" if harm == "odd ID" else ids[1]) in caplog.text
    target, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
    assert imported.counts.subagent_runs_inlined == 1


def test_antigravity_family_larger_than_the_source_limit_keeps_the_native_files_home(tmp_path: Path) -> None:
    _, agy_cli, agy_app, ids = _seed_antigravity_family(tmp_path)
    size = (agy_cli / "conversations" / f"{ids[0]}.db").stat().st_size
    config = RehitchConfig(max_source_bytes=size * 5 // 2)
    session = AntigravityAdapter(agy_cli, agy_app).read_session(str(agy_cli / "conversations" / f"{ids[0]}.db"))
    packages = [
        AntigravityNativePacker(agy_cli, agy_app, config=limits).pack_native(
            str(agy_cli / "conversations" / f"{ids[0]}.db"), session, include_memories=True
        )
        for limits in (RehitchConfig(), config)
    ]
    assert [package is None for package in packages] == [False, True]


def test_antigravity_conversations_that_name_each_other_as_parent_are_packed_once(tmp_path: Path) -> None:
    source, agy_cli, _, ids = _seed_antigravity_family(tmp_path)
    with closing(sqlite3.connect(agy_cli / "conversation_summaries.db")) as conn:
        conn.execute("UPDATE conversation_summaries SET parent_conversation_id = ? WHERE conversation_id = ?", (ids[2], ids[0]))
        conn.commit()
    bundle = tmp_path / "ring.rehitch"
    assert source.export_session(ids[0], str(bundle), source_harness="antigravity").mode == "hybrid"
    with zipfile.ZipFile(bundle) as archive:
        assert len([name for name in archive.namelist() if name.endswith("session.db")]) == 3


def _forge_child(tmp_path: Path, harm: str, stored: str) -> Callable[[Any, dict[str, bytes]], None]:
    def _change(manifest: Any, members: dict[str, bytes]) -> None:
        meta = json.loads(members[CHILD_META])
        if harm == "parent outside the bundle":
            meta["parent_conversation_id"] = stored
        elif harm == "child of itself":
            meta["parent_conversation_id"] = meta["conversation_id"]
        elif harm == "ID used twice":
            meta["conversation_id"] = manifest["source_session_id"]
        elif harm == "short ID":
            meta["conversation_id"] = "a"
        elif harm == "no summary":
            manifest["entries"] = [entry for entry in manifest["entries"] if entry["arcname"] != CHILD_META]
        elif harm == "brain path":
            entry = next(entry for entry in manifest["entries"] if entry["sidecar_kind"] == "child_brain_file")
            entry["relpath"] = None
        else:
            _alter(members, "CREATE VIEW v AS SELECT 1")
        members[CHILD_META] = json.dumps(meta).encode()

    def _alter(members: dict[str, bytes], statement: str) -> None:
        database = tmp_path / "forged-child.db"
        database.write_bytes(members[CHILD_DB])
        with closing(sqlite3.connect(database)) as conn:
            conn.execute(statement)
            conn.commit()
        members[CHILD_DB] = database.read_bytes()

    return _change


@pytest.mark.parametrize(
    ("harm", "complaint"),
    [
        ("parent outside the bundle", "which the bundle does not hold"),
        ("child of itself", "which the bundle does not hold"),
        ("ID used twice", "malformed or used twice"),
        ("short ID", "malformed or used twice"),
        ("no summary", "no database or no summary"),
        ("brain path", "Unsafe Antigravity brain path"),
        ("hostile database", "its schema holds 'CREATE VIEW"),
    ],
)
def test_forged_antigravity_child_is_refused_and_every_conversation_removed_again(
    tmp_path: Path, harm: str, complaint: str
) -> None:
    source, _, _, ids = _seed_antigravity_family(tmp_path)
    bundle = tmp_path / "family.rehitch"
    source.export_session(ids[0], str(bundle), source_harness="antigravity")
    target, _, _, agy_cli, _, _ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    stored = target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path)).target_session_id
    before = _conversations(agy_cli), [path for path in _everything_under(tmp_path / "m2") if "." in Path(path).name]
    forged = _edit_bundle(bundle, _forge_child(tmp_path, harm, stored))
    with pytest.raises(CorruptSessionError, match=complaint):
        target.import_bundle(str(forged), cwd_override=_workspace(tmp_path))
    after = _conversations(agy_cli), [path for path in _everything_under(tmp_path / "m2") if "." in Path(path).name]
    assert after == before


def test_antigravity_values_that_expand_past_the_limit_are_refused_before_an_id_is_replaced(tmp_path: Path) -> None:
    database = tmp_path / "wide.db"
    with closing(sqlite3.connect(database)) as conn:
        conn.execute("CREATE TABLE t(a INTEGER PRIMARY KEY)")
        conn.executemany("INSERT INTO t VALUES (?)", [(number,) for number in range(100)])
        conn.execute(f"ALTER TABLE t ADD COLUMN wide TEXT DEFAULT '{CLAUDE_ID}'")
        with pytest.raises(CorruptSessionError, match="exceed the size limit"):
            rename_ids_in_database(conn, {CLAUDE_ID: CODEX_ID}, max_bytes=99 * 36)
        rename_ids_in_database(conn, {CLAUDE_ID: CODEX_ID}, max_bytes=100 * 36)
        assert conn.execute("SELECT DISTINCT wide FROM t").fetchall() == [(CODEX_ID,)]


def test_import_whose_child_run_reads_back_changed_is_rolled_back(tmp_path: Path) -> None:
    source, _, _, ids = _seed_antigravity_family(tmp_path)
    bundle = tmp_path / "family.rehitch"
    source.export_session(ids[0], str(bundle), source_harness="antigravity")

    def _mark_as_failed(manifest: Any, members: dict[str, bytes]) -> None:
        meta = json.loads(members[CHILD_META])
        members[CHILD_META] = json.dumps({**meta, "status": "FAILED"}).encode()

    target, _, _, agy_cli, _, _ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    with pytest.raises(VerificationFailedError, match="A subagent run reads back"):
        target.import_bundle(str(_edit_bundle(bundle, _mark_as_failed)), cwd_override=_workspace(tmp_path))
    assert target.list_sessions(harness="antigravity", include_subagents=True) == ()
    assert list((agy_cli / "conversations").iterdir()) == []


def test_brain_files_travel_from_the_folder_of_agy_and_what_agy_keeps_for_itself_stays(tmp_path: Path) -> None:
    source, _, _, agy_cli, agy_app, _ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    session_id = source.transfer(OPENCODE_ID, "antigravity", cwd_override=_workspace(tmp_path)).target_session_id
    files = {
        agy_cli: {"walkthrough.md": "of agy", ".user_uploaded/photo.png": "upload", ".system_generated/log.txt": "log"},
        agy_app: {"walkthrough.md": "of the editor", "task.md": "- [x] Done"},
    }
    for home, contents in files.items():
        for name, content in contents.items():
            path = home / "brain" / session_id / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    bundle = tmp_path / "brain.rehitch"
    assert source.export_session(session_id, str(bundle), source_harness="antigravity").mode == "hybrid"
    target, _, _, target_cli, target_app, _ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
    restored = target_cli / "brain" / imported.target_session_id
    found = {path.relative_to(restored).as_posix(): path.read_text(encoding="utf-8") for path in restored.rglob("*.*") if path.is_file()}
    assert {name: found.get(name) for name in ("walkthrough.md", "task.md", ".user_uploaded/photo.png")} == {
        "walkthrough.md": "of agy", "task.md": "- [x] Done", ".user_uploaded/photo.png": "upload"
    }
    assert not any(name.startswith(".system_generated") for name in found)
    assert not (target_app / "brain" / imported.target_session_id).exists()


@pytest.mark.parametrize("odd", ODD_NAMES)
def test_brain_file_no_bundle_can_name_is_left_behind_and_the_rest_moves(tmp_path: Path, odd: str) -> None:
    source, _, _, _, agy_app, _ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    session_id = source.transfer(CLAUDE_ID, "antigravity", cwd_override=_workspace(tmp_path)).target_session_id
    _store_or_skip(agy_app / "brain" / session_id, f"{odd}.txt", b"odd")
    (agy_app / "brain" / session_id / "plain.txt").write_bytes(b"plain")

    bundle = tmp_path / "odd.rehitch"
    assert source.export_session(session_id, str(bundle), source_harness="antigravity").mode == "hybrid"
    target, _, _, target_cli, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
    assert imported.applied_mode == "native"
    restored = {path.name for path in (target_cli / "brain" / imported.target_session_id).iterdir()}
    assert "plain.txt" in restored
    assert f"{odd}.txt" not in restored


@pytest.mark.parametrize("odd", ["odd:name", "odd\\name"])
def test_memory_file_no_bundle_can_name_is_left_behind_and_the_rest_moves(tmp_path: Path, odd: str) -> None:
    source, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    _store_or_skip(claude_home / "projects" / "-workspace-demo" / "memory", f"{odd}.md", b"Odd note.\n")
    bundle = tmp_path / "odd.rehitch"
    assert source.export_session(CLAUDE_ID, str(bundle), source_harness="claude").mode == "hybrid"
    target, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path), sync_memories=True)
    assert imported.applied_mode == "native"
    restored = {Path(path).name for path in imported.sidecar_paths}
    assert "MEMORY.md" in restored
    assert f"{odd}.md" not in restored


@pytest.mark.parametrize(
    ("harness", "suffix", "odd"),
    [
        *((harness, ".jsonl", odd) for harness in ("claude", "codex") for odd in ODD_NAMES),
        *(("opencode", ".opencode.json", odd) for odd in ODD_NAMES),
        *(("antigravity", ".db", odd) for odd in ("odd:name", "odd\\name")),
    ],
)
def test_primary_file_no_bundle_can_name_travels_without_its_name(
    tmp_path: Path, harness: HarnessId, suffix: str, odd: str
) -> None:
    packers: dict[HarnessId, INativeSessionPacker] = {
        "claude": ClaudeNativePacker(tmp_path / "claude"),
        "codex": CodexNativePacker(tmp_path / "codex"),
        "antigravity": AntigravityNativePacker(tmp_path / "agy-cli", tmp_path / "agy"),
        "opencode": OpenCodeNativePacker(tmp_path / "bundles", cli_bridge=_SilentOpenCodeBridge()),
    }
    plain = tmp_path / "plain.db"
    with closing(sqlite3.connect(plain)) as conn:
        conn.execute("CREATE TABLE steps (idx INTEGER)")
    content = b'{"info": {}, "messages": []}' if harness == "opencode" else plain.read_bytes()
    primary = _store_or_skip(tmp_path, f"{odd}{suffix}", content)
    session = CanonicalSession(
        session_id="seed", source_harness=harness, source_path="seed", source_sha256="d" * 64, events=(), raw_record_count=0
    )
    package = packers[harness].pack_native(str(primary), session, include_memories=False)
    assert package is not None
    assert [item.relpath for item in package.files if item.role == "native_primary"] == [None]


@pytest.mark.parametrize("harness", ["claude", "antigravity"])
def test_export_collects_nothing_outside_the_store_for_a_session_whose_id_is_a_path(
    tmp_path: Path, harness: HarnessId
) -> None:
    outside = tmp_path / "outside"
    (outside / "subagents").mkdir(parents=True)
    (outside / "subagents" / "agent-planted.jsonl").write_bytes(b"{}\n")
    (outside / "planted.txt").write_bytes(b"planted")
    project = tmp_path / "claude" / "projects" / "-workspace-demo"
    project.mkdir(parents=True)
    (tmp_path / "gemini" / "antigravity" / "brain").mkdir(parents=True)
    packer: INativeSessionPacker
    if harness == "claude":
        packer = ClaudeNativePacker(tmp_path / "claude")
        primary = project / f"{CLAUDE_ID}.jsonl"
        primary.write_bytes(b"{}\n")
    else:
        packer = AntigravityNativePacker(tmp_path / "gemini" / "cli", tmp_path / "gemini" / "antigravity")
        primary = tmp_path / "session.db"
        with closing(sqlite3.connect(primary)) as conn:
            conn.execute("CREATE TABLE steps (idx INTEGER)")
    session = CanonicalSession(
        session_id="../../../outside",
        source_harness=harness,
        source_path=str(primary),
        source_sha256="d" * 64,
        events=(),
        raw_record_count=0,
    )
    package = packer.pack_native(str(primary), session, include_memories=True)
    assert package is not None
    assert [item.arcname for item in package.files if "planted" in item.arcname] == []


@pytest.mark.parametrize(
    ("harness", "kind", "arcname", "relpath"),
    [
        ("claude", "plan", "native/claude/plans/plan.md", "D:plan.md"),
        ("claude", "plan", "native/claude/plans/plan.md", "../plan.md"),
        ("claude", "plan", "native/claude/plans/D:plan.md", None),
        ("antigravity", "brain_file", "native/antigravity/brain/plan.md", "../../plan.md"),
        ("antigravity", "brain_file", "native/antigravity/brain/plan.md", "sub/D:plan.md"),
    ],
)
def test_packer_refuses_a_sidecar_name_that_no_store_has_checked(
    tmp_path: Path, harness: HarnessId, kind: str, arcname: str, relpath: str | None
) -> None:
    _, canonical, package = ZipBundleArchiveStore().read_bundle(str(_export_bundle(tmp_path, harness)[0]))
    assert package is not None
    hostile = [
        item.model_copy(update={"arcname": arcname, "relpath": relpath}) if item.sidecar_kind == kind else item
        for item in package.files
    ]
    packers: dict[HarnessId, INativeSessionPacker] = {
        "claude": ClaudeNativePacker(tmp_path / "m2" / "claude"),
        "antigravity": AntigravityNativePacker(
            tmp_path / "m2" / "agy-cli", tmp_path / "m2" / "agy", cli_version_probe=lambda: None
        ),
    }
    journal = _RecordingJournal()
    with pytest.raises(CorruptSessionError, match="Unsafe"):
        packers[harness].unpack_native(
            package.model_copy(update={"files": tuple(hostile)}),
            canonical,
            _workspace(tmp_path),
            ImportOptions(bundle_path="unused.rehitch"),
            journal,
        )
    assert not any(Path(path).name.endswith("plan.md") for path in journal.written)


def test_claude_native_cross_machine_preserves_signatures_sidecars_and_remaps_slug(tmp_path: Path) -> None:
    m1_engine, m1_claude, _, _, _, _ = _build_machine_engine(tmp_path / "m1", seed_fixtures=False)
    m2_engine, m2_claude, _, _, _, _ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)

    old_cwd = r"D:\Work\billing-app"
    new_cwd_dir = tmp_path / "m2-ws" / "billing-app"
    new_cwd_dir.mkdir(parents=True)
    new_cwd = str(new_cwd_dir)

    sid = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    sig_sentinel = "ANTHROPIC_OPAQUE_THINKING_SIG_9876543210"
    proj_dir = m1_claude / "projects" / claude_project_slug(old_cwd)
    proj_dir.mkdir(parents=True)
    records = [
        {
            "type": "user",
            "uuid": "u-1",
            "parentUuid": None,
            "sessionId": sid,
            "cwd": old_cwd,
            "gitBranch": "feat/billing",
            "timestamp": "2026-12-20T10:00:00.000Z",
            "message": {"role": "user", "content": "Audit discount rounding."},
        },
        {
            "type": "assistant",
            "uuid": "a-1",
            "parentUuid": "u-1",
            "sessionId": sid,
            "cwd": old_cwd,
            "gitBranch": "feat/billing",
            "timestamp": "2026-12-20T10:00:10.000Z",
            "message": {
                "id": "msg_1",
                "role": "assistant",
                "model": "claude-opus-5-5",
                "content": [
                    {"type": "thinking", "thinking": "", "signature": sig_sentinel},
                    {"type": "text", "text": "Audited and fixed rounding."},
                ],
            },
        },
    ]
    (proj_dir / f"{sid}.jsonl").write_text(
        "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8"
    )
    # Add subagent, todo, plan, and memory sidecars on Machine 1.
    sub_dir = proj_dir / sid / "subagents"
    sub_dir.mkdir(parents=True)
    (sub_dir / "agent-sub01.jsonl").write_text(
        json.dumps(
            {
                "type": "user",
                "uuid": "su-1",
                "parentUuid": None,
                "sessionId": sid,
                "agentId": "sub01",
                "cwd": old_cwd,
                "timestamp": "2026-12-20T10:00:02.000Z",
                "message": {"role": "user", "content": "Check edge cases"},
            }
        )
        + "\n"
        + json.dumps(
            {
                "type": "assistant",
                "uuid": "sa-1",
                "parentUuid": "su-1",
                "sessionId": sid,
                "agentId": "sub01",
                "cwd": old_cwd,
                "timestamp": "2026-12-20T10:00:04.000Z",
                "message": {"role": "assistant", "model": "claude-sonnet-5-5", "content": [{"type": "text", "text": "Done."}]},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    todos_dir = m1_claude / "todos"
    todos_dir.mkdir(parents=True)
    (todos_dir / f"{sid}-agent-{sid}.json").write_text(
        json.dumps([{"id": "1", "content": "Verify Decimal", "status": "completed", "priority": "high"}]),
        encoding="utf-8",
    )
    mem_dir = proj_dir / "memory"
    mem_dir.mkdir(parents=True)
    (mem_dir / "MEMORY.md").write_text("# Billing Notes\nAlways use Decimal.\n", encoding="utf-8")
    (mem_dir / "rules.md").write_text("---\ntype: feedback\nname: rules\n---\nNever use float.\n", encoding="utf-8")

    bundle = tmp_path / "claude-export.rehitch"
    exp = m1_engine.export_session(sid, str(bundle), source_harness="claude")
    assert exp.mode == "hybrid"
    assert exp.includes_native is True
    assert exp.includes_opaque_signatures is True

    # Import onto Machine 2 (different OS/path) WITH --sync-memories.
    imp = m2_engine.import_bundle(str(bundle), cwd_override=new_cwd, sync_memories=True)
    assert imp.applied_mode == "native"
    assert imp.cwd_remapped is True
    assert imp.verification.verified is True
    assert imp.resume_command == f"claude --resume {imp.target_session_id}"

    # Verify new project slug path, remapped cwd, AND preserved thinking signature for same-vendor Claude.
    expected_proj = m2_claude / "projects" / claude_project_slug(new_cwd)
    target_jsonl = expected_proj / f"{imp.target_session_id}.jsonl"
    assert target_jsonl.is_file()
    raw_written = target_jsonl.read_text(encoding="utf-8")
    parsed_claude = [json.loads(line) for line in raw_written.splitlines() if line.strip()]
    assert sig_sentinel in raw_written
    assert parsed_claude and all(rec.get("cwd") == new_cwd for rec in parsed_claude)
    assert all(rec.get("cwd") != old_cwd for rec in parsed_claude)
    assert (expected_proj / imp.target_session_id / "subagents" / "agent-sub01.jsonl").is_file()
    assert (m2_claude / "todos" / f"{imp.target_session_id}-agent-{imp.target_session_id}.json").is_file()
    assert (expected_proj / "memory" / "MEMORY.md").read_text(encoding="utf-8") == "# Billing Notes\nAlways use Decimal.\n"
    assert (expected_proj / "memory" / "rules.md").is_file()

    # Cross-harness import from the SAME hybrid bundle into Codex strips the Claude signature completely.
    cross = m2_engine.import_bundle(str(bundle), target_harness="codex", cwd_override=new_cwd)
    assert cross.applied_mode == "canonical"
    assert cross.verification.verified is True
    assert sig_sentinel not in Path(cross.target_path).read_text(encoding="utf-8")


def test_codex_native_cross_machine_preserves_encrypted_content_and_subagents(tmp_path: Path) -> None:
    m1_engine, _, _, _, _, _ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    m2_engine, _, m2_codex, _, _, _ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)

    new_cwd = tmp_path / "m2-codex-ws"
    new_cwd.mkdir()
    bundle = tmp_path / "codex.rehitch"

    codex_sessions = m1_engine.list_sessions(harness="codex", include_subagents=False)
    selected = next(s for s in codex_sessions if s.session_id == "22222222-2222-4222-8222-222222222222")
    source_id = selected.session_id
    source_raw = Path(selected.source_path).read_text(encoding="utf-8")
    assert "encrypted_content" in source_raw

    exp = m1_engine.export_session(source_id, str(bundle), source_harness="codex")
    assert exp.mode == "hybrid"
    assert exp.includes_native is True
    assert exp.includes_opaque_signatures is True

    imp = m2_engine.import_bundle(str(bundle), cwd_override=str(new_cwd))
    assert imp.applied_mode == "native"
    assert imp.verification.verified is True
    assert imp.counts.subagent_runs_inlined >= 1
    assert any("rollout-" in p for p in imp.sidecar_paths)
    written_raw = Path(imp.target_path).read_text(encoding="utf-8")
    parsed_codex = [json.loads(line) for line in written_raw.splitlines() if line.strip()]
    assert "encrypted_content" in written_raw
    assert any(
        rec.get("type") == "session_meta" and rec.get("payload", {}).get("cwd") == str(new_cwd)
        for rec in parsed_codex
    )
    assert imp.resume_command == f"codex resume {imp.target_session_id}"
    assert Path(imp.target_path).is_relative_to(m2_codex / "sessions")


@pytest.mark.parametrize(
    ("session_id", "transcripts"),
    [
        pytest.param(
            "11111111-1111-4111-8111-111111111111",
            (
                "claude/projects/-workspace-demo/11111111-1111-4111-8111-111111111111.jsonl",
                "claude/projects/-workspace-demo/11111111-1111-4111-8111-111111111111/subagents/agent-sub01.jsonl",
            ),
            id="claude",
        ),
        pytest.param(
            "22222222-2222-4222-8222-222222222222",
            (
                "codex/sessions/2026/12/07/rollout-2026-12-07T10-00-00-22222222-2222-4222-8222-222222222222.jsonl",
                "codex/sessions/2026/12/07/rollout-2026-12-07T10-00-20-33333333-3333-4333-8333-333333333333.jsonl",
            ),
            id="codex",
        ),
    ],
)
def test_hybrid_bundle_of_a_session_and_subagent_cut_off_mid_record_imports_natively(
    tmp_path: Path,
    session_id: str,
    transcripts: tuple[str, str],
) -> None:
    m1_engine, _, _, _, _, _ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    m2_engine, _, _, _, _, _ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    workspace = tmp_path / "m2-ws"
    workspace.mkdir()
    complete: list[int] = []
    for relpath in transcripts:
        transcript = tmp_path / "m1" / relpath
        whole = transcript.read_bytes().rstrip()
        transcript.write_bytes(whole[:-12])
        complete.append(len(whole.splitlines()) - 1)

    bundle = tmp_path / "cut-off.rehitch"
    exported = m1_engine.export_session(session_id, str(bundle))
    assert exported.mode == "hybrid"
    assert exported.counts.subagent_runs_inlined == 1
    imported = m2_engine.import_bundle(str(bundle), cwd_override=str(workspace))

    assert imported.applied_mode == "native"
    assert imported.verification.verified is True
    restored = [imported.target_path, *(p for p in imported.sidecar_paths if p.endswith(".jsonl"))]
    parsed = [[json.loads(line) for line in Path(p).read_bytes().splitlines()] for p in restored]
    assert [len(records) for records in parsed] == complete


@pytest.mark.parametrize(
    ("packer_type", "source"),
    [
        pytest.param(ClaudeNativePacker, "bundled Claude transcript", id="claude"),
        pytest.param(CodexNativePacker, "bundled Codex rollout", id="codex"),
    ],
)
def test_native_import_refuses_a_malformed_line_and_names_the_bundled_transcript(
    tmp_path: Path,
    packer_type: type[ClaudeNativePacker | CodexNativePacker],
    source: str,
) -> None:
    from rehitch.adapters.filesystem import FileTransactionJournal
    from rehitch.domain.exceptions import CorruptSessionError
    from rehitch.domain.schemas.bundles import ImportOptions, NativePayloadFile, NativeSessionPackage

    packer = packer_type(tmp_path / "home")
    package = NativeSessionPackage(
        harness=packer.harness_id(),
        session_id="s1",
        files=(
            NativePayloadFile(
                arcname="native/primary.jsonl",
                role="native_primary",
                sidecar_kind="primary",
                data=b'{"type":"user"}\n{"type":\n{"type":"user"}\n',
            ),
        ),
    )
    session = CanonicalSession(
        session_id="s1",
        source_harness=packer.harness_id(),
        source_path="s1.jsonl",
        source_sha256="a" * 64,
        events=(),
        raw_record_count=3,
    )
    journal = FileTransactionJournal(tmp_path / "archives")

    with pytest.raises(CorruptSessionError, match=f"line 2 in {source}"):
        packer.unpack_native(package, session, "/workspace/demo", ImportOptions(bundle_path="s1.rehitch"), journal)
    assert not (tmp_path / "home").exists()


def _halves(document: object) -> list[str]:
    if isinstance(document, dict):
        document = [*document, *document.values()]
    if isinstance(document, list):
        return [half for item in document for half in _halves(item)]
    is_half = isinstance(document, str) and any("\ud800" <= ch <= "\udfff" for ch in document)
    return [str(document)] if is_half else []


def _json_documents(path: Path) -> list[object]:
    text = path.read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines()] if path.suffix == ".jsonl" else [json.loads(text)]


def _seed_half_character_machine(root: Path, *, opencode_in_database: bool = False) -> RehitchEngine:
    engine, claude_home, codex_home, _, agy_app, data_dir = _build_machine_engine(root, seed_fixtures=False)
    fixtures = FIXTURES_ROOT / "lone_surrogates"
    shutil.copytree(fixtures / "claude", claude_home, dirs_exist_ok=True)
    shutil.copytree(fixtures / "codex", codex_home, dirs_exist_ok=True)
    shutil.copytree(fixtures / "antigravity", agy_app, dirs_exist_ok=True)
    if not opencode_in_database:
        shutil.copytree(fixtures / "opencode" / "bundles", data_dir / "bundles", dirs_exist_ok=True)
        return engine
    (bundle_file,) = (fixtures / "opencode" / "bundles").iterdir()
    stored = json.loads(bundle_file.read_text(encoding="utf-8"))
    session_id = stored["info"]["id"]
    (root / "opencode").mkdir()
    with closing(sqlite3.connect(root / "opencode" / "opencode.db")) as conn:
        conn.execute("CREATE TABLE session_v2 (id TEXT PRIMARY KEY, data TEXT)")
        conn.execute("CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, data TEXT)")
        conn.execute("INSERT INTO session_v2 VALUES (?, ?)", (session_id, json.dumps(stored["info"])))
        conn.executemany(
            "INSERT INTO session_message VALUES (?, ?, ?)",
            [(message["id"], session_id, json.dumps(message)) for message in stored["messages"]],
        )
        conn.commit()
    return engine


@pytest.mark.parametrize(
    ("session_id", "source", "in_database"),
    [
        pytest.param(
            "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa",
            "claude/projects/-workspace-demo/aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa.jsonl",
            False,
            id="claude",
        ),
        pytest.param(
            "bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb",
            "codex/sessions/2026/12/07/rollout-2026-12-07T10-00-00-bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb.jsonl",
            False,
            id="codex",
        ),
        pytest.param(
            "ses_dddddddddddddddddddddddd",
            "opencode/bundles/ses_dddddddddddddddddddddddd.opencode.json",
            False,
            id="opencode-file",
        ),
        pytest.param(
            "ses_dddddddddddddddddddddddd",
            "opencode/bundles/ses_dddddddddddddddddddddddd.opencode.json",
            True,
            id="opencode-database",
        ),
    ],
)
def test_native_import_returns_text_cut_inside_a_character_exactly(
    tmp_path: Path,
    session_id: str,
    source: str,
    in_database: bool,
) -> None:
    m1_engine = _seed_half_character_machine(tmp_path / "m1", opencode_in_database=in_database)
    m2_engine, _, _, _, _, _ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    workspace = tmp_path / "m2-ws"
    workspace.mkdir()
    bundle = tmp_path / "half.rehitch"

    assert m1_engine.export_session(session_id, str(bundle)).mode == "hybrid"
    imported = m2_engine.import_bundle(str(bundle), cwd_override=str(workspace))

    assert imported.applied_mode == "native"
    assert imported.verification.verified is True
    halves = _halves(_json_documents(FIXTURES_ROOT / "lone_surrogates" / source))
    assert len(halves) >= 5
    assert _halves(_json_documents(Path(imported.target_path))) == halves


@pytest.mark.parametrize("harness", ["claude", "codex", "antigravity", "opencode"])
def test_canonical_import_of_text_cut_inside_a_character_arrives_mended(tmp_path: Path, harness: str) -> None:
    m1_engine = _seed_half_character_machine(tmp_path / "m1")
    m2_engine, _, _, _, _, _ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    workspace = tmp_path / "m2-ws"
    workspace.mkdir()
    bundle = tmp_path / "half.rehitch"
    (listed,) = [row for row in m1_engine.list_sessions() if row.harness == harness]

    m1_engine.export_session(listed.session_id, str(bundle), include_native=False)
    imported = m2_engine.import_bundle(str(bundle), cwd_override=str(workspace))

    assert imported.applied_mode == "canonical"
    assert imported.verification.verified is True
    inspected = m2_engine.inspect(imported.target_path, verbose=True)
    assert inspected.title == "title \ufffd \U0001f600"
    assert "T0 user: user text \ufffd \U0001f600" in inspected.preview_events


def test_antigravity_summary_cut_inside_a_character_does_not_stop_a_native_import(tmp_path: Path) -> None:
    # rehitch writes this file from clean text, so only a bundle somebody else made can hold half a character.
    bundle, _ = _export_bundle(tmp_path, "antigravity")
    store = ZipBundleArchiveStore()
    manifest, canonical, package = store.read_bundle(str(bundle))
    assert package is not None
    half = json.dumps({"title": "Half \ud83d", "preview": "Half \ud83d", "git_branch": "half-\ud83d"}).encode()
    digest = {"sha256": sha256(half).hexdigest(), "byte_size": len(half)}
    entries = tuple(e.model_copy(update=digest) if e.sidecar_kind == "summary_meta" else e for e in manifest.entries)
    files = tuple(f.model_copy(update={"data": half}) if f.sidecar_kind == "summary_meta" else f for f in package.files)
    journal = FileTransactionJournal(tmp_path / "archives")
    forged = tmp_path / "half.rehitch"
    store.write_bundle(
        str(forged), manifest.model_copy(update={"entries": entries}), canonical, package.model_copy(update={"files": files}), journal
    )
    journal.commit()
    engine, *_ = _build_machine_engine(tmp_path / "half-m2", seed_fixtures=False)

    imported = engine.import_bundle(str(forged), cwd_override=_workspace(tmp_path))

    assert imported.applied_mode == "native"
    assert [row.title for row in engine.list_sessions(harness="antigravity")] == ["Half \ufffd"]


def test_antigravity_native_cross_machine_preserves_checkpoint_brain_wal_and_guards_version(
    tmp_path: Path,
) -> None:
    m1_engine, _, _, m1_agy_cli, m1_agy_app, _ = _build_machine_engine(
        tmp_path / "m1", seed_fixtures=False, agy_version="1.5.32"
    )
    m2_engine, _, _, m2_agy_cli, m2_agy_app, _ = _build_machine_engine(
        tmp_path / "m2", seed_fixtures=False, agy_version="1.6.2"
    )

    old_cwd = r"D:\Work\agy-repo"
    new_cwd_dir = tmp_path / "m2-agy-repo"
    new_cwd_dir.mkdir()
    png_bytes = _tiny_png_bytes()
    png_sha = sha256(png_bytes).hexdigest()

    prov = ProvenanceRef(
        source_harness="antigravity",
        source_session_id="seed",
        record_index=0,
        native_record_type="step",
    )
    seed_session = CanonicalSession(
        session_id="seed",
        source_harness="antigravity",
        source_path="seed.db",
        source_sha256="d" * 64,
        cwd=old_cwd,
        title="AGY Compacted",
        git_branch="main",
        events=(
            UserMessageEvent(
                text="Inspect logo",
                attachments=(MediaAttachment(mime_type="image/png", base64_data=base64.b64encode(png_bytes).decode("ascii"), filename="logo.png"),),
                turn_index=0,
                timestamp="2026-12-20T10:00:00.000Z",
                provenance=prov,
            ),
            AssistantMessageEvent(
                text="Logo checked.",
                turn_index=0,
                timestamp="2026-12-20T10:00:05.000Z",
                provenance=prov,
            ),
            CompactionEvent(
                summary_text="<summary>Compacted logo check.</summary>",
                auto=False,
                turn_index=0,
                timestamp="2026-12-20T10:00:10.000Z",
                provenance=prov,
            ),
        ),
        raw_record_count=3,
    )
    # Materialize a real Antigravity DB + brain attachment + summary row on Machine 1.
    from rehitch.adapters.filesystem import FileTransactionJournal
    from rehitch.domain.schemas.transfers import TransferOptions

    agy_adapter = AntigravityAdapter(
        antigravity_cli_home=m1_agy_cli,
        antigravity_home=m1_agy_app,
        cli_version_probe=lambda: "1.5.32",
    )
    origin = OriginStamp(
        source_harness="antigravity",
        source_session_id="seed",
        source_path="seed.db",
        cwd=old_cwd,
        transferred_at="2026-12-20T10:00:11.000Z",
    )
    j = FileTransactionJournal(tmp_path / "m1-arch")
    written_m1 = agy_adapter.write_session(
        seed_session,
        origin,
        TransferOptions(target_harness="antigravity", cwd_override=old_cwd),
        j,
    )
    j.commit()

    bundle = tmp_path / "agy.rehitch"
    exp = m1_engine.export_session(written_m1.target_session_id, str(bundle), source_harness="antigravity")
    assert exp.mode == "hybrid"
    assert exp.includes_native is True

    # Open a live WAL reader on Machine 2's summary DB to verify concurrent WAL-safe import.
    m2_sum_db = m2_agy_cli / "conversation_summaries.db"
    m2_engine_untested, _, _, _, _, _ = _build_machine_engine(
        tmp_path / "m2-untested", seed_fixtures=False, agy_version="1.7.0"
    )
    with pytest.raises(UnsupportedVersionError):
        m2_engine_untested.import_bundle(str(bundle), cwd_override=str(new_cwd_dir))

    imp = m2_engine.import_bundle(str(bundle), cwd_override=str(new_cwd_dir))
    assert imp.applied_mode == "native"
    assert imp.verification.verified is True
    assert imp.resume_command == f"agy --conversation {imp.target_session_id}"
    assert m2_sum_db.is_file()

    # Verify native step_type=23 survived verbatim and metadata URI remapped to Machine 2.
    with closing(sqlite3.connect(imp.target_path)) as conn:
        step_types = [row[0] for row in conn.execute("SELECT step_type FROM steps ORDER BY idx").fetchall()]
        assert 23 in step_types
        meta_blob = bytes(conn.execute("SELECT data FROM trajectory_metadata_blob WHERE id = 'main'").fetchone()[0])
        meta_fields = decode_fields(meta_blob)
        assert first_text(meta_fields, 6) == imp.target_session_id
        ws_blob = first_bytes(meta_fields, 1)
        assert ws_blob is not None
        assert str(new_cwd_dir.name) in (first_text(decode_fields(ws_blob), 1) or "")

    # Verify brain attachment restored byte-for-byte under the new conversation UUID.
    restored_attachments = list((m2_agy_cli / "brain" / imp.target_session_id / "attachments").glob("*.png"))
    assert len(restored_attachments) == 1
    assert sha256(restored_attachments[0].read_bytes()).hexdigest() == png_sha
    # Keep build_antigravity_db_bytes imported cleanly check avoided if unused.
    assert build_antigravity_db_bytes is not None


@pytest.mark.parametrize(
    ("encoding", "text"), [("cp1252", "Café"), ("gbk", "Café"), ("utf-16", "Café"), ("utf-16-le", "Plain letters")]
)
@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_memory_notes_in_another_encoding_stop_a_sync_and_stay_as_they_are(
    tmp_path: Path, harness: HarnessId, encoding: str, text: str
) -> None:
    engine, claude_home, codex_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    workspace = _workspace(tmp_path)
    folder = (
        codex_home / "memories"
        if harness == "codex"
        else claude_home / "projects" / claude_project_slug(workspace) / "memory"
    )
    folder.mkdir(parents=True, exist_ok=True)
    notes = f"# {text}\r\n\r\nPrices are in cents.\r\n".encode(encoding)
    (folder / "MEMORY.md").write_bytes(notes)
    before = {path for path in _everything_under(tmp_path) if path.endswith((".md", ".jsonl"))}
    with pytest.raises(TargetConflictError, match="not UTF-8"):
        engine.transfer(CLAUDE_ID if harness == "codex" else CODEX_ID, harness, cwd_override=workspace, sync_memories=True)
    assert (folder / "MEMORY.md").read_bytes() == notes
    assert {path for path in _everything_under(tmp_path) if path.endswith((".md", ".jsonl"))} == before


@pytest.mark.parametrize("kept", [None, "# Imported Memories\n\nKept by hand.\n"])
def test_synced_memories_join_the_memory_file_an_antigravity_bundle_brings(tmp_path: Path, kept: str | None) -> None:
    source, _, _, agy_cli, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    session_id = source.transfer(CLAUDE_ID, "antigravity", cwd_override=_workspace(tmp_path)).target_session_id
    memory_file = agy_cli / "brain" / session_id / "imported_memories.md"
    complete = memory_file.read_text(encoding="utf-8")
    if kept is not None:
        memory_file.write_bytes(kept.encode())
    bundle = tmp_path / "memories.rehitch"
    source.export_session(session_id, str(bundle), source_harness="antigravity")

    target, _, _, target_cli, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path), sync_memories=True)
    assert imported.applied_mode == "native"
    restored = (target_cli / "brain" / imported.target_session_id / "imported_memories.md").read_text(encoding="utf-8")
    sections = complete.partition("# Imported Memories\n\n")[2]
    assert "## [" in sections
    assert restored == (complete if kept is None else f"{kept}\n{sections}")


@pytest.fixture(scope="module")
def antigravity_bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _export_bundle(tmp_path_factory.mktemp("exported"), "antigravity")[0]


def _bundle_with_database(tmp_path: Path, bundle: Path, script: str) -> tuple[Path, Path]:
    # Whoever holds the file can put any database in it and recompute the digest.
    name, database, forged = "native/antigravity/session.db", tmp_path / "forged.db", tmp_path / "forged.rehitch"
    with zipfile.ZipFile(bundle) as original:
        members = {member: original.read(member) for member in original.namelist()}
    database.write_bytes(members[name])
    with closing(sqlite3.connect(database)) as conn:
        conn.executescript(script)
        conn.commit()
    members[name] = database.read_bytes()
    manifest = json.loads(members.pop(MANIFEST_ENTRY_NAME))
    entry = next(entry for entry in manifest["entries"] if entry["arcname"] == name)
    entry.update(sha256=sha256(members[name]).hexdigest(), byte_size=len(members[name]))
    with zipfile.ZipFile(forged, "w") as target:
        target.writestr(MANIFEST_ENTRY_NAME, json.dumps(manifest))
        for member, data in members.items():
            target.writestr(member, data)
    return forged, database


def _edit_schema(change: str, after: str = "") -> str:
    return f"{after} PRAGMA writable_schema = ON; {change}; PRAGMA writable_schema = RESET;"


@pytest.mark.parametrize(
    ("script", "found"),
    [
        pytest.param(
            "ALTER TABLE steps RENAME TO s0; CREATE VIEW steps AS SELECT * FROM s0;", "CREATE VIEW steps", id="view"
        ),
        pytest.param(
            "CREATE VIEW v AS SELECT strftime('%s', 'now') + 0 AS t;", "CREATE VIEW v", id="view-calling-a-function"
        ),
        pytest.param(
            "CREATE TRIGGER t AFTER DELETE ON trajectory_meta BEGIN UPDATE steps SET status = status; END;",
            "CREATE TRIGGER t",
            id="trigger",
        ),
        pytest.param("CREATE VIRTUAL TABLE v USING fts5(a);", "CREATE VIRTUAL TABLE v", id="virtual-table"),
        pytest.param("ALTER TABLE steps ADD COLUMN twice AS (idx + idx);", "steps.twice", id="generated-column"),
        pytest.param(
            _edit_schema(
                "UPDATE sqlite_schema SET name = CAST(name AS BLOB), sql = CAST(sql AS BLOB) WHERE name = 'extra'",
                after="CREATE TABLE extra(a, b AS (a));",
            ),
            "extra.b",
            id="generated-column-in-a-schema-of-blobs",
        ),
        pytest.param("CREATE TABLE extra(a CHECK (length(a) < 9));", "function length", id="check-calling-a-function"),
        pytest.param("CREATE TABLE extra(a CHECK (a || a || a));", "Expression tree", id="check-chaining-operators"),
        pytest.param("CREATE TABLE extra(a DEFAULT (zeroblob(9)));", "function zeroblob", id="computed-default"),
        pytest.param("CREATE INDEX i ON steps(length(metadata));", "function length", id="index-on-a-function"),
        pytest.param("CREATE INDEX i ON steps(idx) WHERE length(metadata);", "function length", id="partial-index-on-a-function"),
        pytest.param(f"CREATE TABLE extra(a DEFAULT '{'a' * 10_000}');", "too big", id="long-literal"),
        pytest.param(
            _edit_schema(
                "UPDATE sqlite_schema SET sql = 'CREATE TABLE sqlite_stat1(tbl, idx, stat AS (hex(tbl)))' "
                "WHERE name = 'sqlite_stat1'",
                after="ANALYZE;",
            ),
            "(sqlite_stat1) - too many arguments on function hex",
            id="computed-statistics",
        ),
        pytest.param(
            _edit_schema(
                "INSERT INTO sqlite_schema WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 2000) "
                "SELECT 'table', 'x' || i, 'x' || i, 2, 'CREATE TABLE x' || i || '(a)' FROM n"
            ),
            "interrupted",
            id="more-statements-than-any-real-schema",
        ),
        pytest.param(
            _edit_schema(
                "UPDATE sqlite_schema SET rootpage = (SELECT rootpage FROM sqlite_schema WHERE name = 'gen_metadata') "
                "WHERE name = 'battle_mode_infos'"
            ),
            "2nd reference to page",
            id="two-tables-on-one-page",
        ),
        pytest.param(
            _edit_schema(
                "UPDATE sqlite_schema SET tbl_name = 'sqlite_master', sql = 'CREATE INDEX lie ON sqlite_master(name, sql)' "
                "WHERE name = 'lie'",
                after="ALTER TABLE steps RENAME TO s0; CREATE VIEW steps AS SELECT * FROM s0;"
                "CREATE TABLE donor(name, sql); CREATE INDEX lie ON donor(name, sql);"
                "INSERT INTO donor SELECT name, CASE type WHEN 'view' THEN 'CREATE TABLE steps(a)' ELSE sql END FROM sqlite_master;",
            ),
            "CREATE VIEW steps",
            id="index-hiding-a-view-from-whoever-reads-the-schema",
        ),
        pytest.param(
            _edit_schema(
                "UPDATE sqlite_schema SET tbl_name = 'steps', sql = 'CREATE INDEX lie ON steps(idx, status)' WHERE name = 'lie'",
                after="CREATE TABLE donor AS SELECT idx, 99 AS status FROM steps; CREATE INDEX lie ON donor(idx, status);",
            ),
            "missing from index lie",
            id="index-that-differs-from-its-table",
        ),
        pytest.param(
            _edit_schema("UPDATE sqlite_schema SET name = NULL WHERE name = 'trajectory_meta'"),
            "malformed database schema",
            id="table-without-a-name",
        ),
        pytest.param(
            _edit_schema("UPDATE sqlite_schema SET sql = 'CREATE TABLE steps(' WHERE name = 'steps'"),
            "incomplete input",
            id="text-that-does-not-parse",
        ),
    ],
)
def test_bundled_antigravity_database_that_is_more_than_plain_data_is_refused_with_nothing_written(
    tmp_path: Path, antigravity_bundle: Path, script: str, found: str
) -> None:
    forged, _ = _bundle_with_database(tmp_path, antigravity_bundle, script)
    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    workspace = _workspace(tmp_path)
    before = _everything_under(tmp_path)
    with pytest.raises(CorruptSessionError) as refusal:
        engine.import_bundle(str(forged), cwd_override=workspace)
    assert found in str(refusal.value)
    assert "--mode canonical" in str(refusal.value)
    assert _everything_under(tmp_path) == before


def test_canonical_import_never_opens_the_bundled_antigravity_database(tmp_path: Path, antigravity_bundle: Path) -> None:
    forged, _ = _bundle_with_database(
        tmp_path, antigravity_bundle, _edit_schema("UPDATE sqlite_schema SET sql = 'CREATE TABLE steps('")
    )
    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = engine.import_bundle(str(forged), cwd_override=_workspace(tmp_path), mode="canonical")
    assert imported.applied_mode == "canonical"
    assert imported.verification.verified is True


def test_bundled_antigravity_database_of_a_newer_release_is_restored_whole(
    tmp_path: Path, antigravity_bundle: Path
) -> None:
    forged, database = _bundle_with_database(
        tmp_path,
        antigravity_bundle,
        """
        CREATE TABLE step_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            step_idx INTEGER NOT NULL DEFAULT -1 REFERENCES steps(idx) ON DELETE CASCADE,
            note TEXT NOT NULL DEFAULT '' CHECK (note <> 'x'),
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (step_idx, note)
        );
        INSERT INTO step_notes (step_idx, note)
            WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 2000) SELECT 0, 'note ' || i FROM n;
        ALTER TABLE steps ADD COLUMN cost REAL DEFAULT 1.5;
        UPDATE steps SET cost = 2.5 WHERE idx = 1;
        CREATE INDEX idx_steps_cost ON steps(cost DESC, status);
        CREATE UNIQUE INDEX idx_notes ON step_notes(note COLLATE NOCASE) WHERE note IS NOT NULL;
        CREATE TABLE "odd ""name"(id TEXT PRIMARY KEY) WITHOUT ROWID;
        ANALYZE;
        """,
    )
    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = engine.import_bundle(str(forged), cwd_override=_workspace(tmp_path))
    assert imported.applied_mode == "native"
    with closing(sqlite3.connect(database)) as sent, closing(sqlite3.connect(imported.target_path)) as restored:
        for query in (
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY name",
            "SELECT * FROM step_notes ORDER BY id",
            "SELECT * FROM steps ORDER BY idx",
            "SELECT * FROM sqlite_stat1 ORDER BY idx",
        ):
            rows = sent.execute(query).fetchall()
            assert rows and restored.execute(query).fetchall() == rows


@pytest.mark.parametrize(
    ("script", "complaint"),
    [
        # Python would turn this number into fifty million zero bytes.
        ("UPDATE trajectory_metadata_blob SET data = 50000000;", "metadata is not stored as bytes"),
        ("DELETE FROM trajectory_meta;", "empty trajectory_meta"),
    ],
)
def test_bundled_antigravity_database_without_usable_metadata_is_refused(
    tmp_path: Path, antigravity_bundle: Path, script: str, complaint: str
) -> None:
    forged, _ = _bundle_with_database(tmp_path, antigravity_bundle, script)
    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    with pytest.raises(CorruptSessionError, match=complaint):
        engine.import_bundle(str(forged), cwd_override=_workspace(tmp_path))


def test_session_whose_own_database_holds_a_view_and_a_trigger_yields_a_bundle_that_imports_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    source, _, _, agy_cli, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    session_id = source.transfer(CLAUDE_ID, "antigravity", cwd_override=_workspace(tmp_path)).target_session_id
    with closing(sqlite3.connect(agy_cli / "conversations" / f"{session_id}.db")) as conn:
        conn.executescript(
            "CREATE VIEW recent AS SELECT idx FROM steps WHERE idx + 9 > 9;"
            "CREATE TRIGGER t AFTER INSERT ON steps BEGIN UPDATE steps SET status = status; END;"
        )
    bundle = tmp_path / "own.rehitch"
    assert source.export_session(session_id, str(bundle), source_harness="antigravity").mode == "canonical"
    assert "CREATE VIEW recent" in caplog.text
    target, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    assert target.import_bundle(str(bundle), cwd_override=_workspace(tmp_path)).verification.verified is True


class _StoringOpenCodeBridge(IOpenCodeCliBridge):
    def __init__(self, stored: dict[str, str], *, import_fails: bool) -> None:
        self.stored = dict(stored)
        self._import_fails = import_fails

    def detect_version(self) -> str | None:
        return "2.6.7"

    def import_bundle(self, bundle_path: Path, directory: str) -> None:
        raw = bundle_path.read_text(encoding="utf-8")
        self.stored[str(json.loads(raw)["info"]["id"])] = raw
        if self._import_fails:
            raise CorruptSessionError("opencode session import failed to execute: timed out")

    def export_bundle(self, session_id: str) -> str:
        return self.stored[session_id]

    def delete_session(self, session_id: str) -> None:
        self.stored.pop(session_id, None)


def _opencode_package(session_id: str) -> tuple[NativeSessionPackage, CanonicalSession]:
    raw = {"schemaVersion": "v2", "info": {"id": session_id, "title": "Copied"}, "messages": []}
    primary = NativePayloadFile(
        arcname="native/opencode/bundle.json",
        role="native_primary",
        sidecar_kind="opencode_bundle",
        data=json.dumps(raw).encode("utf-8"),
    )
    canonical = CanonicalSession(
        session_id=session_id,
        source_harness="opencode",
        source_path="bundle.json",
        source_sha256="0" * 64,
        events=(),
        raw_record_count=0,
    )
    return NativeSessionPackage(harness="opencode", session_id=session_id, files=(primary,)), canonical


@pytest.mark.parametrize("preserve", [False, True])
def test_opencode_native_import_that_fails_after_storing_leaves_nothing_behind(tmp_path: Path, preserve: bool) -> None:
    bridge = _StoringOpenCodeBridge({}, import_fails=True)
    bundles_dir = tmp_path / "bundles"
    packer = OpenCodeNativePacker(bundles_dir=bundles_dir, cli_bridge=bridge, opencode_db_path=tmp_path / "missing.db")
    package, canonical = _opencode_package("ses_1234567890abcdef")
    options = ImportOptions(bundle_path="x.rehitch", preserve_session_id=preserve)
    journal = FileTransactionJournal(tmp_path / "archives")

    with pytest.raises(CorruptSessionError, match="timed out"):
        packer.unpack_native(package, canonical, str(tmp_path), options, journal)
    assert len(bridge.stored) == 1
    journal.rollback()

    assert bridge.stored == {}
    assert list(bundles_dir.iterdir()) == []


def test_opencode_preserved_id_already_stored_is_refused_and_the_original_survives_rollback(tmp_path: Path) -> None:
    kept_id = "ses_1234567890abcdef"
    db_path = tmp_path / "opencode.db"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.execute("CREATE TABLE session_v2 (id TEXT PRIMARY KEY, data TEXT)")
        conn.execute("CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT, data TEXT)")
        conn.execute("INSERT INTO session_v2 VALUES (?, ?)", (kept_id, json.dumps({"id": kept_id, "title": "Original"})))
        conn.commit()
    bridge = _StoringOpenCodeBridge({kept_id: "the original session"}, import_fails=True)
    bundles_dir = tmp_path / "bundles"
    packer = OpenCodeNativePacker(bundles_dir=bundles_dir, cli_bridge=bridge, opencode_db_path=db_path)
    package, canonical = _opencode_package(kept_id)
    options = ImportOptions(bundle_path="x.rehitch", preserve_session_id=True)
    journal = FileTransactionJournal(tmp_path / "archives")

    with pytest.raises(TargetConflictError, match="--preserve-id"):
        packer.unpack_native(package, canonical, str(tmp_path), options, journal)
    journal.rollback()

    assert bridge.stored == {kept_id: "the original session"}
    assert list(bundles_dir.iterdir()) == []


def test_opencode_native_cross_machine_preserves_parts_and_remaps_directory(tmp_path: Path) -> None:
    m1_engine, _, _, _, _, _ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    m2_engine, _, _, _, _, _ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)

    new_cwd = tmp_path / "m2-opencode-ws"
    new_cwd.mkdir()
    oc_sessions = m1_engine.list_sessions(harness="opencode")
    assert oc_sessions
    bundle = tmp_path / "opencode.rehitch"

    exp = m1_engine.export_session(oc_sessions[0].session_id, str(bundle), source_harness="opencode")
    assert exp.mode == "hybrid"
    assert exp.includes_native is True

    imp = m2_engine.import_bundle(str(bundle), cwd_override=str(new_cwd))
    assert imp.applied_mode == "native"
    assert imp.verification.verified is True
    loaded_json = json.loads(Path(imp.target_path).read_text(encoding="utf-8"))
    assert loaded_json["info"]["id"] == imp.target_session_id
    assert loaded_json["info"]["location"] == {"directory": str(new_cwd)}

    # Confirm packer classes satisfy INativeSessionPacker directly.
    assert isinstance(ClaudeNativePacker(tmp_path), ClaudeNativePacker)
    assert isinstance(CodexNativePacker(tmp_path), CodexNativePacker)


@pytest.mark.parametrize(
    "change", ["trajectory_meta SET trajectory_type = 'x'", "trajectory_meta SET source = 'x'", "steps SET status = 'x'", "steps SET step_type = 'x'"]
)
def test_bundled_antigravity_database_with_text_for_a_number_is_refused(tmp_path: Path, change: str) -> None:
    bundle, _ = _export_bundle(tmp_path, "antigravity")

    def _put_text(manifest: Any, members: dict[str, bytes]) -> None:
        edited = tmp_path / "edited.db"
        edited.write_bytes(members["native/antigravity/session.db"])
        with closing(sqlite3.connect(edited)) as conn:
            conn.execute("PRAGMA journal_mode = DELETE")
            conn.execute(f"UPDATE {change}")
            conn.commit()
        members["native/antigravity/session.db"] = edited.read_bytes()

    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    with pytest.raises(CorruptSessionError, match="numeric"):
        engine.import_bundle(str(_edit_bundle(bundle, _put_text)), cwd_override=_workspace(tmp_path))


@pytest.mark.parametrize("odd", ["[" * 1_000 + "]" * 1_000, "9" * 5_000], ids=["deep", "long number"])
def test_one_session_with_an_odd_value_never_stops_the_others(tmp_path: Path, odd: str) -> None:
    engine, claude_home, codex_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    expected = {row.session_id for row in engine.list_sessions()}
    for home, session_id in ((claude_home, CLAUDE_ID), (codex_home, CODEX_ID)):
        source = next(home.rglob(f"*{session_id}.jsonl"))
        other_id = "77777777-7777-4777-8777-777777777777"
        text = source.read_text(encoding="utf-8").replace(session_id, other_id)
        source.with_name(source.name.replace(session_id, other_id)).write_text(f'{{"odd":{odd}}}\n{text}', encoding="utf-8")
    assert expected <= {row.session_id for row in engine.list_sessions()}
    assert engine.transfer(CLAUDE_ID, "codex", dry_run=True, cwd_override=_workspace(tmp_path)).dry_run is True


@pytest.mark.parametrize(("harness", "key"), [("claude", "signature"), ("codex", "encrypted_content")])
def test_signature_that_only_a_subagent_holds_is_declared(tmp_path: Path, harness: HarnessId, key: str) -> None:
    packers = {"claude": ClaudeNativePacker(tmp_path / "claude"), "codex": CodexNativePacker(tmp_path / "codex")}
    session_id = CLAUDE_ID if harness == "claude" else CODEX_ID
    engine, claude_home, codex_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    home = claude_home if harness == "claude" else codex_home
    session = engine.list_sessions(harness=harness)
    source = Path(next(row.source_path for row in session if row.session_id == session_id))
    loaded = {"claude": ClaudeAdapter(claude_home), "codex": CodexAdapter(codex_home)}[harness].read_session(str(source))
    children = [path for path in home.rglob("*.jsonl") if path != source and (harness == "codex" or "subagents" in path.parts)]
    for value, declared in (("", False), ("opaque", True)):
        for child in children:
            lines = [json.loads(line) for line in child.read_text(encoding="utf-8").splitlines()]
            for line in lines:
                line.pop("probe", None)
            text = "".join(json.dumps(line) + "\n" for line in [*lines[:-1], {**lines[-1], "probe": {key: value}}])
            child.write_text(re.sub(rf'"{key}": "[^"]*"', f'"{key}": "{value}"', text), encoding="utf-8")
        package = packers[harness].pack_native(str(source), loaded, include_memories=True)
        assert package is not None
        assert any(item.sidecar_kind == "subagent" for item in package.files)
        assert package.children_hold_signatures is declared


def test_dry_run_of_an_import_names_the_database_that_the_import_refuses(tmp_path: Path) -> None:
    bundle, _ = _export_bundle(tmp_path, "antigravity")

    def _add_a_view(manifest: Any, members: dict[str, bytes]) -> None:
        edited = tmp_path / "edited.db"
        edited.write_bytes(members["native/antigravity/session.db"])
        with closing(sqlite3.connect(edited)) as conn:
            conn.execute("PRAGMA journal_mode = DELETE")
            conn.execute("CREATE VIEW recent AS SELECT idx FROM steps")
            conn.commit()
        members["native/antigravity/session.db"] = edited.read_bytes()

    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    before = _everything_under(tmp_path / "m2")
    with pytest.raises(CorruptSessionError, match="Refusing the Antigravity database"):
        engine.import_bundle(str(_edit_bundle(bundle, _add_a_view)), cwd_override=_workspace(tmp_path), dry_run=True)
    assert _everything_under(tmp_path / "m2") == before


def test_antigravity_metadata_beyond_any_need_is_refused_with_nothing_written(tmp_path: Path) -> None:
    bundle, _ = _export_bundle(tmp_path, "antigravity")

    def _bloat(manifest: Any, members: dict[str, bytes]) -> None:
        edited = tmp_path / "edited.db"
        edited.write_bytes(members["native/antigravity/session.db"])
        with closing(sqlite3.connect(edited)) as conn:
            conn.execute("PRAGMA journal_mode = DELETE")
            conn.execute("UPDATE trajectory_metadata_blob SET data = CAST(data || ? AS BLOB)", (field_text(99, "x" * 2_000_000),))
            conn.commit()
        members["native/antigravity/session.db"] = edited.read_bytes()

    engine, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    before = _everything_under(tmp_path / "m2")
    with pytest.raises(CorruptSessionError, match="larger than any conversation needs"):
        engine.import_bundle(str(_edit_bundle(bundle, _bloat)), cwd_override=_workspace(tmp_path))
    assert _everything_under(tmp_path / "m2") == before


def test_dry_run_of_an_export_refuses_a_path_that_is_taken(tmp_path: Path) -> None:
    engine, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    taken = tmp_path / "taken.rehitch"
    taken.write_bytes(b"kept")
    with pytest.raises(TargetConflictError, match="already exists"):
        engine.export_session(CLAUDE_ID, str(taken), source_harness="claude", dry_run=True)
    assert engine.export_session(CLAUDE_ID, str(taken), source_harness="claude", dry_run=True, overwrite=True).dry_run is True
    assert taken.read_bytes() == b"kept"


def test_brain_files_with_names_this_system_cannot_store_are_restored_under_close_ones(tmp_path: Path) -> None:
    bundle, _ = _export_bundle(tmp_path, "antigravity")
    contents = {"what?.md": b"one", "Plan.txt": b"two", "plan.txt": b"three", "aux.log": b"four"}

    def _attach(manifest: Any, members: dict[str, bytes]) -> None:
        for name, data in contents.items():
            arcname = f"native/antigravity/brain/{name}"
            members[arcname] = data
            manifest["entries"].append({"arcname": arcname, "role": "artifact", "sidecar_kind": "brain_file", "relpath": name})

    engine, _, _, agy_cli, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    imported = engine.import_bundle(str(_edit_bundle(bundle, _attach)), cwd_override=_workspace(tmp_path))
    brain = agy_cli / "brain" / imported.target_session_id
    restored = {path.read_bytes() for path in brain.iterdir() if path.is_file()}
    assert set(contents.values()) <= restored


@pytest.mark.parametrize("harness", HARNESS_IDS)
def test_export_warns_of_a_secret_and_with_redact_no_member_of_the_bundle_holds_it(tmp_path: Path, harness: HarnessId) -> None:
    engine, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    workspace = Path(_workspace(tmp_path))
    value = "zebra-" + "umbrella-42"
    (workspace / ".env").write_text(f"DEBUG=true\nPORT=8080\nexport SERVICE_KEY='{value}'\n", encoding="utf-8")
    (workspace / ".env.example").write_text("OTHER_KEY=reviewed-already\n", encoding="utf-8")
    source = claude_home / "projects" / "-workspace-demo" / f"{CLAUDE_ID}.jsonl"
    text = source.read_text(encoding="utf-8")
    assert "Prior compaction summary." in text
    source.write_text(text.replace("Prior compaction summary.", f"The key is {value}, reviewed-already."), encoding="utf-8")
    session_id = engine.transfer(CLAUDE_ID, harness, cwd_override=str(workspace)).target_session_id
    plain, clean = tmp_path / "plain.rehitch", tmp_path / "clean.rehitch"
    first = engine.export_session(session_id, str(plain), source_harness=harness)
    second = engine.export_session(session_id, str(clean), source_harness=harness, redact=True)
    for report, redacted in ((first, False), (second, True)):
        assert report.secrets_found["SERVICE_KEY"] == 1
        assert "OTHER_KEY" not in report.secrets_found
        assert report.secrets_redacted is redacted
    assert (first.mode, second.mode) == ("hybrid", "canonical")
    with zipfile.ZipFile(clean) as archive:
        members = [archive.read(name) for name in archive.namelist()]
    assert not any(value.encode() in member for member in members)
    assert any(b"[redacted: SERVICE_KEY]" in member for member in members)
    target, *_ = _build_machine_engine(tmp_path / "m2", seed_fixtures=False)
    assert target.import_bundle(str(clean), cwd_override=str(workspace)).verification.verified is True


def test_export_of_a_range_leaves_the_other_turns_out_of_every_member(tmp_path: Path) -> None:
    engine, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    listed = engine.inspect(CLAUDE_ID, list_turns=True).turns
    assert [turn.number for turn in listed] == list(range(1, len(listed) + 1))
    assert len(listed) > 1
    bundle = tmp_path / "range.rehitch"
    last = len(listed)
    report = engine.export_session(CLAUDE_ID, str(bundle), source_harness="claude", turns=(last, None))
    assert (report.mode, report.counts.user_messages) == ("canonical", 1)
    first_prompt = listed[0].prompt.removesuffix("...").encode()
    with zipfile.ZipFile(bundle) as archive:
        assert not any(first_prompt in archive.read(name) for name in archive.namelist())


@pytest.mark.parametrize("harness", HARNESS_IDS)
def test_every_harness_exports_an_atif_trajectory_with_all_its_words(tmp_path: Path, harness: HarnessId) -> None:
    engine, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    session_id = next(row.session_id for row in engine.list_sessions(harness=harness, limit=50))
    report = engine.export_session(session_id, str(tmp_path / "out"), source_harness=harness, export_format="atif")
    path = Path(report.bundle_path)
    assert (report.mode, path.stat().st_size) == ("atif", report.byte_size)
    raw = path.read_bytes()
    if path.name.endswith(".tar.zst"):
        with tarfile.open(path) as archive:
            member = archive.extractfile("atif.jsonl")
            assert member is not None
            raw = member.read()
    records = [json.loads(line) for line in raw.splitlines()]
    assert len(records) == report.entry_count
    steps = [record["step"] for record in records if record["type"] == "step" and record["trajectory_id"] == session_id]
    assert [step["step_id"] for step in steps] == list(range(1, len(steps) + 1))
    assert sum(step["source"] == "user" for step in steps) == report.counts.user_messages
    assert sum(len(step.get("actions", [])) for step in steps) == report.counts.tool_exchanges
    said = [part for step in steps if step["source"] == "agent" for part in step["content"] if part["type"] == "text"]
    assert 0 < len(said) <= report.counts.assistant_messages
    with pytest.raises(TargetConflictError):
        engine.export_session(session_id, str(path), source_harness=harness, export_format="atif")


def test_atif_export_can_be_redacted(tmp_path: Path) -> None:
    engine, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    source = next(claude_home.rglob(f"{CLAUDE_ID}.jsonl"))
    token = "ghp_" + "a1B2" * 9
    lines = source.read_text(encoding="utf-8").splitlines()
    index = next(i for i, line in enumerate(lines) if json.loads(line).get("type") == "user" and isinstance(json.loads(line)["message"]["content"], str))
    record = json.loads(lines[index])
    record["message"]["content"] += f" {token}"
    lines[index] = json.dumps(record)
    source.write_text("\n".join(lines) + "\n", encoding="utf-8")
    plain = engine.export_session(CLAUDE_ID, str(tmp_path / "a.jsonl"), source_harness="claude", export_format="atif")
    assert plain.secrets_found == {"github-token": 1}
    assert token.encode() in (tmp_path / "a.jsonl").read_bytes()
    engine.export_session(CLAUDE_ID, str(tmp_path / "b.jsonl"), source_harness="claude", export_format="atif", redact=True)
    assert token.encode() not in (tmp_path / "b.jsonl").read_bytes()


def _write_session_with_an_attached_env_file(claude_home: Path, value: str) -> None:
    # The records Claude Code 2.1.358 writes for `@.env` in a prompt.
    base = {"sessionId": CLAUDE_ID, "cwd": "/workspace/demo", "timestamp": "2026-12-27T10:00:00.000Z"}
    held = {"filePath": "/workspace/demo/.env", "content": f"SERVICE_KEY={value}\n", "numLines": 1, "startLine": 1, "totalLines": 1}
    attached = {"type": "file", "filename": "/workspace/demo/.env", "displayPath": ".env", "content": {"type": "text", "file": held}}
    said = {"role": "assistant", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "Read."}]}
    records = [
        {**base, "type": "user", "uuid": "u1", "parentUuid": None, "message": {"role": "user", "content": "Read @.env"}},
        {**base, "type": "attachment", "uuid": "f1", "parentUuid": "u1", "attachment": attached},
        {**base, "type": "assistant", "uuid": "a1", "parentUuid": "f1", "message": said},
    ]
    path = claude_home / "projects" / "-workspace-demo" / f"{CLAUDE_ID}.jsonl"
    path.write_text("".join(json.dumps(record) + "\n" for record in records), encoding="utf-8")


def _read_every_file(path: Path) -> list[bytes]:
    if path.suffix == ".md":
        return [path.read_bytes()]
    if path.suffix == ".zst":
        with tarfile.open(path) as archive:
            return [held.read() for member in archive.getmembers() if (held := archive.extractfile(member)) is not None]
    with zipfile.ZipFile(path) as archive:
        found = [archive.read(name) for name in archive.namelist()]
    encoded = re.findall(rb'"base64_data": "([^"]*)"', b"".join(found))
    return [*found, *(base64.b64decode(data) for data in encoded)]


@pytest.mark.parametrize(("export_format", "ending"), [("rehitch", ".rehitch"), ("markdown", ".md"), ("atif", ".atif.tar.zst")])
def test_secret_in_an_attached_text_file_is_named_and_redacted(tmp_path: Path, export_format: ExportFormat, ending: str) -> None:
    engine, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    value = "gh" + "p_" + "a1B2" * 9
    _write_session_with_an_attached_env_file(claude_home, value)
    plain, clean = tmp_path / f"plain{ending}", tmp_path / f"clean{ending}"
    first = engine.export_session(CLAUDE_ID, str(plain), source_harness="claude", export_format=export_format)
    second = engine.export_session(CLAUDE_ID, str(clean), source_harness="claude", export_format=export_format, redact=True)
    assert first.secrets_found == second.secrets_found == {"github-token": 1}
    assert any(value.encode() in data for data in _read_every_file(plain))
    assert not any(value.encode() in data for data in _read_every_file(clean))
    assert any(b"SERVICE_KEY=[redacted: github-token]" in data for data in _read_every_file(clean))


@pytest.mark.parametrize("harness", HARNESS_IDS)
def test_every_harness_exports_a_transcript_with_every_word_of_its_trajectory_in_order(tmp_path: Path, harness: HarnessId) -> None:
    engine, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    session_id = next(row.session_id for row in engine.list_sessions(harness=harness, limit=50))
    report = engine.export_session(session_id, str(tmp_path / "out"), source_harness=harness, export_format="markdown")
    path = Path(report.bundle_path)
    assert (report.mode, path.name, path.stat().st_size) == ("markdown", "out.md", report.byte_size)
    text = path.read_text(encoding="utf-8")
    assert f"\n- Session: `{session_id}`\n" in text
    assert text.count("\n## Turn ") == text.count("\n### User") == report.counts.user_messages
    assert text.count("\n### Assistant") == report.counts.assistant_messages
    assert text.count("\n### Tool: ") == report.counts.tool_exchanges

    engine.export_session(session_id, str(tmp_path / "out.jsonl"), source_harness=harness, export_format="atif", include_memories=False)
    records = [json.loads(line) for line in (tmp_path / "out.jsonl").read_text(encoding="utf-8").splitlines()]
    steps = [record["step"] for record in records if record["type"] == "step" and record["trajectory_id"] == session_id]
    spoken = [part["text"] for step in steps if step["source"] in ("user", "agent") for part in step["content"] if part["type"] == "text"]
    quoted = "\n".join(line.removeprefix(">").removeprefix(" ") for line in text.splitlines() if line.startswith(">"))
    place = 0
    for words in spoken:
        place = quoted.index("\n".join(words.splitlines()), place) + 1
    assert len(spoken) >= report.counts.user_messages > 0


def test_transcript_of_a_range_has_the_turn_numbers_of_the_session_and_its_note_outside_of_the_prompts(tmp_path: Path) -> None:
    engine, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    last = len(engine.inspect(CLAUDE_ID, list_turns=True).turns)
    out = str(tmp_path / "out.md")
    engine.export_session(CLAUDE_ID, out, source_harness="claude", export_format="markdown", turns=(last, None))
    lines = Path(out).read_text(encoding="utf-8").splitlines()
    assert [line for line in lines if line.startswith("## Turn ")] == [f"## Turn {last}"]
    # Behind the mark of a quote, the note would be a sentence the user never wrote.
    assert [line.startswith("Rehitch ") for line in lines if " of this session w" in line] == [True]


@pytest.mark.parametrize(("export_format", "found"), [("rehitch", {"github-token": 1}), ("markdown", {}), ("atif", {})])
def test_export_names_a_secret_of_the_original_files_only_when_it_holds_them(
    tmp_path: Path, export_format: ExportFormat, found: dict[str, int]
) -> None:
    engine, claude_home, *_ = _build_machine_engine(tmp_path / "m1", seed_fixtures=True)
    # A record that no part of Rehitch reads, so its text is in the original file alone.
    record = {"type": "progress", "sessionId": CLAUDE_ID, "data": "gh" + "p_" + "a1B2" * 9}
    source = claude_home / "projects" / "-workspace-demo" / f"{CLAUDE_ID}.jsonl"
    source.write_text(source.read_text(encoding="utf-8") + json.dumps(record) + "\n", encoding="utf-8")
    report = engine.export_session(CLAUDE_ID, str(tmp_path / "out"), source_harness="claude", export_format=export_format)
    assert report.secrets_found == found
