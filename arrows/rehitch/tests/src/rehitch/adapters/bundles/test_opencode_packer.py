import json
import sqlite3
import zipfile
from collections.abc import Callable
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest

from rehitch.adapters.bundles import OpenCodeNativePacker
from rehitch.adapters.filesystem import resolve_paths
from rehitch.adapters.harnesses.opencode import IOpenCodeCliBridge, OpenCodeAdapter
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.bundles import MANIFEST_ENTRY_NAME
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.facade.engine import RehitchEngine, RehitchEngineBuilder
from rehitch.services.formatting import format_rehitch_event

FAMILY = Path(__file__).resolve().parents[4] / "fixtures" / "opencode" / "family-2.6.sql"

type Session = dict[str, Any]


class _OpenCodeStore(IOpenCodeCliBridge):

    # The import and delete rules of OpenCode 2.6.7, taken from packages/core/src/session/transfer.ts and session.ts.

    def __init__(
        self, version: str | None = "opencode v2.6.7", fails_at: int | None = None, db_path: Path | None = None
    ) -> None:
        self.sessions: dict[str, Session] = {}
        self._db_path = db_path
        self._version = version
        self._fails_at = fails_at

    def detect_version(self) -> str | None:
        return self._version

    def import_bundle(self, bundle_path: Path, directory: str) -> None:
        if len(self.sessions) + 1 == self._fails_at:
            raise CorruptSessionError("opencode session import failed to execute: timed out")
        loaded = json.loads(bundle_path.read_text(encoding="utf-8"))
        info, messages = loaded["info"], loaded["messages"]
        assert {"id", "projectID", "cost", "tokens", "time", "location"} <= info.keys()
        assert info["location"].keys() == {"directory"}
        taken = {message["id"] for session in self.sessions.values() for message in session["messages"]}
        if info["id"] in self.sessions or taken & {message["id"] for message in messages}:
            raise CorruptSessionError("Session already exists")
        assert info.get("parentID") is None or info["parentID"] in self.sessions
        settled = [msg for msg in messages if msg["type"] != "assistant" or msg["time"].get("completed")]
        self.sessions[info["id"]] = {"info": {**info, "location": {"directory": directory}}, "messages": settled}
        if self._db_path is not None:
            self._store(self._db_path, info, directory, settled)

    def _store(self, db_path: Path, info: Session, directory: str, messages: list[Session]) -> None:
        with closing(sqlite3.connect(db_path)) as conn:
            if conn.execute("SELECT 1 FROM sqlite_master").fetchone() is None:
                tables = FAMILY.read_text(encoding="utf-8").partition("INSERT INTO")[0]
                conn.executescript(tables)
            conn.execute(
                "INSERT INTO session_v2 (id, project_id, parent_id, slug, directory, title, version, time_created,"
                " time_updated, time_idle, idle_outcome) VALUES (?, 'p', ?, 's', ?, ?, '2.6.7', 1, 2, 2, ?)",
                (info["id"], info.get("parentID"), directory.replace("\\", "/"), info["title"], info.get("outcome")),
            )
            for seq, message in enumerate(messages, start=1):
                data = json.dumps({key: value for key, value in message.items() if key not in {"id", "type"}})
                conn.execute(
                    "INSERT INTO session_message VALUES (?, ?, ?, ?, 1, 1, ?)",
                    (message["id"], info["id"], message["type"], seq, data),
                )
            conn.commit()

    def export_bundle(self, session_id: str) -> str:
        return json.dumps(self.sessions[session_id])

    def delete_session(self, session_id: str) -> None:
        self.sessions.pop(session_id, None)
        for child_id in [key for key, item in self.sessions.items() if item["info"].get("parentID") == session_id]:
            self.delete_session(child_id)


def _engine(root: Path, bridge: _OpenCodeStore) -> RehitchEngine:
    data_dir, db_path = root / "data", root / "opencode" / "opencode.db"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    names = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "ANTIGRAVITY_CLI_HOME", "ANTIGRAVITY_HOME", "OPENCODE_CONFIG_DIR")
    paths = resolve_paths(
        {"REHITCH_DATA_HOME": str(data_dir), "OPENCODE_DB_PATH": str(db_path), **{name: str(root / name) for name in names}}
    )
    bundles = data_dir / "bundles"
    return (
        RehitchEngineBuilder()
        .with_paths(paths)
        .with_adapter(OpenCodeAdapter(opencode_db_path=db_path, bundles_dir=bundles, cli_bridge=bridge))
        .with_native_packer(OpenCodeNativePacker(bundles_dir=bundles, cli_bridge=bridge, opencode_db_path=db_path))
        .with_entry_points(False)
        .build()
    )


def _export_family(tmp_path: Path, *changes: str) -> Path:
    source = _engine(tmp_path / "m1", _OpenCodeStore())
    with closing(sqlite3.connect(tmp_path / "m1" / "opencode" / "opencode.db")) as conn:
        conn.executescript(FAMILY.read_text(encoding="utf-8"))
        for change in changes:
            conn.execute(change)
        conn.commit()
    bundle = tmp_path / "family.rehitch"
    assert source.export_session("ses_parent", str(bundle), source_harness="opencode").mode == "hybrid"
    return bundle


def _workspace(tmp_path: Path) -> str:
    (tmp_path / "workspace").mkdir(exist_ok=True)
    return str(tmp_path / "workspace")


def _edit_child(bundle: Path, change: Callable[[Session], None]) -> Path:
    with zipfile.ZipFile(bundle) as original:
        members = {name: original.read(name) for name in original.namelist()}
    manifest = json.loads(members.pop(MANIFEST_ENTRY_NAME))
    child = json.loads(members["native/opencode/children/1.json"])
    change(child)
    members["native/opencode/children/1.json"] = json.dumps(child).encode("utf-8")
    edited = bundle.with_name("edited.rehitch")
    with zipfile.ZipFile(edited, "w") as target:
        for entry in manifest["entries"]:
            data = members[entry["arcname"]]
            entry.update(sha256=sha256(data).hexdigest(), byte_size=len(data))
            target.writestr(entry["arcname"], data)
        target.writestr(MANIFEST_ENTRY_NAME, json.dumps(manifest))
    return edited


def _titles(store: _OpenCodeStore) -> dict[str, str | None]:
    names = {key: item["info"]["title"] for key, item in store.sessions.items()}
    return {item["info"]["title"]: names.get(item["info"].get("parentID")) for item in store.sessions.values()}


FAMILY_TREE = {"Review the invoice code": None, "Audit app.py": "Review the invoice code", "Check rounding": "Audit app.py"}


def test_child_sessions_arrive_as_sessions_of_their_own_under_new_linked_ids(tmp_path: Path) -> None:
    store = _OpenCodeStore()
    imported = _engine(tmp_path / "m2", store).import_bundle(str(_export_family(tmp_path)), cwd_override=_workspace(tmp_path))
    assert (imported.applied_mode, imported.verification.verified, len(imported.sidecar_paths)) == ("native", True, 2)
    assert _titles(store) == FAMILY_TREE
    assert {"ses_parent", "ses_child", "ses_grandchild"}.isdisjoint(store.sessions)
    assert {item["info"]["location"]["directory"] for item in store.sessions.values()} == {_workspace(tmp_path)}
    assert not any("permissions" in item["info"] or "permission" in item["info"] for item in store.sessions.values())


def test_every_mention_of_a_child_session_names_its_new_id(tmp_path: Path) -> None:
    store = _OpenCodeStore()
    imported = _engine(tmp_path / "m2", store).import_bundle(str(_export_family(tmp_path)), cwd_override=_workspace(tmp_path))
    (child_id,) = [key for key, item in store.sessions.items() if item["info"].get("parentID") == imported.target_session_id]
    asked, called, reported, answered, _ = store.sessions[imported.target_session_id]["messages"]
    state = called["content"][2]["state"]
    assert state["metadata"]["sessionID"] == child_id
    assert child_id in state["content"][0]["text"]
    assert f'sessionID="{child_id}"' in reported["text"]
    assert asked["text"] == f"Review {child_id} and this diagram."
    assert answered["content"][0]["text"] == f"The audit of {child_id} found a rounding error."


def test_import_leaves_no_copy_behind_once_opencode_holds_the_family(tmp_path: Path) -> None:
    root, bundle = tmp_path / "m2", _export_family(tmp_path)
    engine = _engine(root, _OpenCodeStore(db_path=root / "opencode" / "opencode.db"))
    imported = engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
    assert imported.verification.verified is True
    assert imported.target_path == f"{root / 'opencode' / 'opencode.db'}#{imported.target_session_id}"
    assert list((root / "data" / "bundles").iterdir()) == []
    moved = engine.transfer(imported.target_session_id, "opencode", cwd_override=_workspace(tmp_path))
    assert moved.verification.verified is True
    assert list((root / "data" / "bundles").iterdir()) == []
    with closing(sqlite3.connect(root / "opencode" / "opencode.db")) as conn:
        conn.execute("DELETE FROM session_v2")
        conn.commit()
    assert engine.list_sessions(harness="opencode", include_subagents=True) == ()


def test_signature_that_only_a_child_session_holds_is_declared(tmp_path: Path) -> None:
    unsigned = "UPDATE session_part SET data = json_remove(data, '$.native') WHERE message_id = 'msg_y2'"
    signed = "UPDATE session_part SET data = json_set(data, '$.native', json('{\"signature\":\"X\"}')), type = 'reasoning' WHERE message_id = 'msg_g2'"
    for changes, declared in (((unsigned,), False), ((unsigned, signed), True)):
        root = tmp_path / str(declared)
        root.mkdir()
        manifest = _engine(root / "m2", _OpenCodeStore()).inspect_bundle(str(_export_family(root, *changes)))
        assert manifest.includes_opaque_signatures is declared


def test_same_family_can_be_imported_twice_into_one_store(tmp_path: Path) -> None:
    store, bundle = _OpenCodeStore(), _export_family(tmp_path)
    engine = _engine(tmp_path / "m2", store)
    for _ in range(2):
        assert engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path)).verification.verified is True
    assert len(store.sessions) == 6


@pytest.mark.parametrize("fails_at", [1, 2, 3])
def test_import_that_fails_at_any_member_of_a_family_leaves_none_behind(tmp_path: Path, fails_at: int) -> None:
    store = _OpenCodeStore(fails_at=fails_at)
    bundle = _export_family(tmp_path)
    with pytest.raises(CorruptSessionError, match="timed out"):
        _engine(tmp_path / "m2", store).import_bundle(str(bundle), cwd_override=_workspace(tmp_path))
    assert store.sessions == {}
    assert list((tmp_path / "m2" / "data" / "bundles").iterdir()) == []


def test_export_without_memories_leaves_those_of_a_child_session_behind(tmp_path: Path) -> None:
    note = MemorySnapshotEvent(
        scope="project",
        category="project",
        title="MEMORY.md",
        content="Discounts subtract.",
        source_path="MEMORY.md",
        turn_index=0,
        provenance=ProvenanceRef(source_harness="claude", source_session_id="seed", record_index=0),
    )
    text = json.dumps({"text": f"{format_rehitch_event(note)}\n\nAudit app.py", "time": {"created": 1796637601000}})
    _export_family(tmp_path)
    with closing(sqlite3.connect(tmp_path / "m1" / "opencode" / "opencode.db")) as conn:
        conn.execute("UPDATE session_message SET data = ? WHERE id = 'msg_c1'", (text,))
        conn.commit()
    bundle = tmp_path / "quiet.rehitch"
    engine = _engine(tmp_path / "m1", _OpenCodeStore())
    assert engine.export_session("ses_parent", str(bundle), source_harness="opencode", include_memories=False).mode == "canonical"
    with zipfile.ZipFile(bundle) as archive:
        assert not any(b"Discounts subtract." in archive.read(name) for name in archive.namelist())


@pytest.mark.parametrize("parent", ["ses_stored", None, "ses_child"], ids=["stored session", "none", "itself"])
def test_child_whose_parent_is_not_in_the_bundle_is_refused(tmp_path: Path, parent: str | None) -> None:
    store = _OpenCodeStore()
    store.sessions["ses_stored"] = {"info": {"id": "ses_stored", "title": "Stored"}, "messages": []}
    edited = _edit_child(_export_family(tmp_path), lambda child: child["info"].update(parentID=parent))
    for dry_run in (True, False):
        with pytest.raises(CorruptSessionError, match="does not belong"):
            _engine(tmp_path / "m2", store).import_bundle(str(edited), cwd_override=_workspace(tmp_path), dry_run=dry_run)
    assert list(store.sessions) == ["ses_stored"]


def test_without_the_command_a_family_becomes_files_that_carry_on_whole(tmp_path: Path) -> None:
    engine = _engine(tmp_path / "m2", _OpenCodeStore(version=None))
    imported = engine.import_bundle(str(_export_family(tmp_path)), cwd_override=_workspace(tmp_path))
    assert imported.verification.verified is True
    assert imported.resume_command.count("opencode session import --standalone --directory ") == 3
    assert [item.session_id for item in engine.list_sessions(harness="opencode") if not item.is_subagent] == [
        imported.target_session_id
    ]
    onward = tmp_path / "onward.rehitch"
    assert engine.export_session(imported.target_path, str(onward), source_harness="opencode").mode == "hybrid"
    store = _OpenCodeStore()
    _engine(tmp_path / "m3", store).import_bundle(str(onward), cwd_override=_workspace(tmp_path))
    assert _titles(store) == FAMILY_TREE


def test_answer_and_tool_call_cut_off_in_the_source_survive_the_import(tmp_path: Path) -> None:
    unfinished = (
        "UPDATE session_message SET data = json_remove(data, '$.time.completed') WHERE id = 'msg_y2'",
        "UPDATE session_part SET data = json_set(data, '$.state.status', 'running') WHERE message_id = 'msg_y2' AND ordinal = 2",
    )
    store = _OpenCodeStore()
    engine = _engine(tmp_path / "m2", store)
    imported = engine.import_bundle(str(_export_family(tmp_path, *unfinished)), cwd_override=_workspace(tmp_path))
    assert imported.verification.verified is True
    call = store.sessions[imported.target_session_id]["messages"][1]["content"][2]
    assert (call["state"]["status"], call["state"]["input"]["agent"]) == ("error", "explore")


def test_session_of_opencode_1_exports_a_neutral_bundle_because_no_later_release_imports_it(tmp_path: Path) -> None:
    bridge = _OpenCodeStore()
    engine = _engine(tmp_path / "m1", bridge)
    with closing(sqlite3.connect(tmp_path / "m1" / "opencode" / "opencode.db")) as conn:
        conn.execute("CREATE TABLE session (id TEXT PRIMARY KEY, directory TEXT, title TEXT, time_created INTEGER)")
        conn.execute("CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, data TEXT)")
        conn.execute("CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT, data TEXT)")
        conn.execute("INSERT INTO session VALUES ('ses_old', '/workspace/demo', 'Old', 1796637600000)")
        for number, (role, text) in enumerate((("user", "Hi"), ("assistant", "Hello")), start=1):
            conn.execute("INSERT INTO message VALUES (?, 'ses_old', ?)", (f"msg_{number}", json.dumps({"role": role})))
            part = json.dumps({"type": "text", "text": text})
            conn.execute("INSERT INTO part VALUES (?, ?, 'ses_old', ?)", (f"prt_{number}", f"msg_{number}", part))
        conn.commit()
    bundle = tmp_path / "old.rehitch"
    assert engine.export_session("ses_old", str(bundle), source_harness="opencode").mode == "canonical"
    assert engine.import_bundle(str(bundle), cwd_override=_workspace(tmp_path)).verification.verified is True
    ((_, stored),) = bridge.sessions.items()
    assert stored["messages"][0]["text"].endswith("Hi")
