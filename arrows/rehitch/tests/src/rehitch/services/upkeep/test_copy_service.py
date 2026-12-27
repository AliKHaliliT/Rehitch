import json
import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from rehitch.adapters.filesystem import resolve_paths
from rehitch.adapters.harnesses.antigravity import AntigravityAdapter
from rehitch.adapters.harnesses.opencode import IOpenCodeCliBridge, OpenCodeAdapter, OpenCodeCopyKeeper
from rehitch.adapters.upkeep import FolderUpkeepStore
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.provenance import HARNESS_IDS, HarnessId
from rehitch.domain.schemas.upkeep import BackupRecord
from rehitch.facade.engine import RehitchEngine, RehitchEngineBuilder

SOURCE_ID = "77777777-7777-4777-8777-777777777777"
TABLES = (Path(__file__).resolve().parents[4] / "fixtures" / "opencode" / "family-2.6.sql").read_text(encoding="utf-8")


class _StoringBridge(IOpenCodeCliBridge):
    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self.refuses = False
        with closing(sqlite3.connect(db_path)) as conn:
            conn.executescript(TABLES.partition("INSERT INTO")[0])

    def detect_version(self) -> str | None:
        return "opencode v2.6.7"

    def import_bundle(self, bundle_path: Path, directory: str) -> None:
        loaded: dict[str, Any] = json.loads(bundle_path.read_text(encoding="utf-8"))
        info = loaded["info"]
        with closing(sqlite3.connect(self._db_path)) as conn:
            conn.execute(
                "INSERT INTO session_v2 (id, project_id, slug, directory, title, version, time_created, time_updated,"
                " time_idle) VALUES (?, 'p', 's', ?, ?, '2.6.7', 1, 2, 2)",
                (info["id"], directory.replace("\\", "/"), info["title"]),
            )
            for seq, message in enumerate(loaded["messages"], start=1):
                data = json.dumps({key: value for key, value in message.items() if key not in {"id", "type"}})
                row = (message["id"], info["id"], message["type"], seq, data)
                conn.execute("INSERT INTO session_message VALUES (?, ?, ?, ?, 1, 1, ?)", row)
            conn.commit()

    def export_bundle(self, session_id: str) -> str:
        raise CorruptSessionError(session_id)

    def delete_session(self, session_id: str) -> None:
        if self.refuses:
            return
        with closing(sqlite3.connect(self._db_path)) as conn:
            conn.execute("DELETE FROM session_message WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM session_v2 WHERE id = ?", (session_id,))
            conn.commit()


class _Machine:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.data = root / "data"
        self.workspace = root / "shop"
        self.workspace.mkdir()
        self.database = root / "opencode" / "opencode.db"
        self.database.parent.mkdir()
        self.bridge = _StoringBridge(self.database)
        names = ("CLAUDE_CONFIG_DIR", "CODEX_HOME", "ANTIGRAVITY_CLI_HOME", "ANTIGRAVITY_HOME", "OPENCODE_CONFIG_DIR")
        paths = {"REHITCH_DATA_HOME": str(self.data), "OPENCODE_DB_PATH": str(self.database)}
        self._paths = resolve_paths(paths | {name: str(root / name) for name in names})
        self.source = root / "CLAUDE_CONFIG_DIR" / "projects" / "shop" / f"{SOURCE_ID}.jsonl"
        self.source.parent.mkdir(parents=True)
        self.turns = 0
        self.work()

    def engine(self, config: RehitchConfig | None = None) -> RehitchEngine:
        cli, app = self._paths.antigravity_cli_home, self._paths.antigravity_home
        bundles = self.data / "bundles"
        return (
            RehitchEngineBuilder()
            .with_config(config or RehitchConfig())
            .with_paths(self._paths)
            .with_adapter(
                AntigravityAdapter(antigravity_cli_home=cli, antigravity_home=app, cli_version_probe=lambda: "1.6.2")
            )
            .with_adapter(OpenCodeAdapter(opencode_db_path=self.database, bundles_dir=bundles, cli_bridge=self.bridge))
            .with_copy_keeper(OpenCodeCopyKeeper(self.database, bundles, self.bridge))
            .with_entry_points(False)
            .build()
        )

    def work(self) -> None:
        self.turns += 1
        now = f"2026-12-20T10:{self.turns:02d}:00.000Z"
        base = {"sessionId": SOURCE_ID, "cwd": str(self.workspace), "version": "2.1.358", "timestamp": now}
        last = f"a{self.turns - 1}" if self.turns > 1 else None
        said = {"role": "assistant", "model": "claude-opus-5-5", "content": [{"type": "text", "text": f"Say {self.turns}"}]}
        records = [
            {**base, "type": "user", "uuid": f"u{self.turns}", "parentUuid": last,
             "message": {"role": "user", "content": f"Ask {self.turns}"}},
            {**base, "type": "assistant", "uuid": f"a{self.turns}", "parentUuid": f"u{self.turns}", "message": said},
        ]
        with self.source.open("a", encoding="utf-8") as handle:
            handle.writelines(json.dumps(record) + "\n" for record in records)

    def ids(self, engine: RehitchEngine, harness: HarnessId) -> set[str]:
        return {row.session_id for row in engine.list_sessions(harness=harness, limit=100)} - {SOURCE_ID}

    def add_prompt(self, harness: HarnessId, path: str) -> None:
        if harness == "opencode":
            with closing(sqlite3.connect(self.database)) as conn:
                data = json.dumps({"text": "One more", "time": {"created": 5}})
                session_id = path.rpartition("#")[2]
                conn.execute("INSERT INTO session_message VALUES ('msg_new', ?, 'user', 99, 1, 1, ?)", (session_id, data))
                conn.commit()
        elif harness == "antigravity":
            with closing(sqlite3.connect(path)) as conn:
                conn.execute("DELETE FROM steps WHERE idx = (SELECT MAX(idx) FROM steps)")
                conn.commit()
        else:
            file = Path(path)
            lines = file.read_text(encoding="utf-8").splitlines()
            prompt = next(line for line in lines if "Ask 1" in line)
            last = json.loads(next(line for line in reversed(lines) if "Say 1" in line))
            added = prompt.replace("Ask 1", "One more")
            if harness == "claude":
                added = json.dumps({**json.loads(added), "uuid": "new", "parentUuid": last["uuid"]})
            with file.open("a", encoding="utf-8") as handle:
                handle.write(added + "\n")


@pytest.fixture
def machine(tmp_path: Path) -> _Machine:
    return _Machine(tmp_path)


@pytest.mark.parametrize("target", HARNESS_IDS)
def test_replace_leaves_one_copy_and_a_backup_that_brings_the_old_one_back(machine: _Machine, target: HarnessId) -> None:
    engine = machine.engine()
    first = engine.transfer(SOURCE_ID, target)
    if target == "antigravity":
        log = machine.root / "ANTIGRAVITY_CLI_HOME" / "brain" / first.target_session_id / "system.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("opened", encoding="utf-8")
        # Opening a conversation makes agy 1.6.4 clear its title.
        with closing(sqlite3.connect(machine.root / "ANTIGRAVITY_CLI_HOME" / "conversation_summaries.db")) as conn:
            conn.execute("UPDATE conversation_summaries SET title = ''")
            conn.commit()
    machine.work()
    second = engine.transfer(SOURCE_ID, target, replace=True)
    copy = second.earlier_copy
    assert copy is not None
    assert (copy.state, copy.session_id, copy.note) == ("replaced", first.target_session_id, None)
    assert machine.ids(engine, target) == {second.target_session_id}
    assert machine.source.is_file()
    left = [p for p in machine.root.rglob("*") if first.target_session_id in p.name and p != Path(copy.backup_path or "")]
    assert left == []
    if target == "antigravity":
        home = machine.root / "ANTIGRAVITY_CLI_HOME"
        with closing(sqlite3.connect(home / "conversation_summaries.db")) as conn:
            assert conn.execute("SELECT conversation_id FROM conversation_summaries").fetchall() == [(second.target_session_id,)]
        cache = (home / "jetbox_summaries_proto.pb").read_bytes()
        assert first.target_session_id.encode() not in cache
        assert second.target_session_id.encode() in cache
    assert copy.backup_path is not None
    restored = engine.import_bundle(copy.backup_path, target_harness=target, mode="canonical")
    assert restored.counts.user_messages == 1


@pytest.mark.parametrize("target", HARNESS_IDS)
def test_replace_leaves_a_copy_alone_that_changed_after_it_was_made(machine: _Machine, target: HarnessId) -> None:
    engine = machine.engine()
    first = engine.transfer(SOURCE_ID, target)
    machine.add_prompt(target, first.target_path)
    second = engine.transfer(SOURCE_ID, target, replace=True)
    assert second.earlier_copy is not None
    assert (second.earlier_copy.state, second.earlier_copy.note) == ("kept", "changed after it was made")
    assert machine.ids(engine, target) == {first.target_session_id, second.target_session_id}
    assert not (machine.data / "backups").exists()


def test_replace_leaves_a_copy_alone_that_is_open(machine: _Machine) -> None:
    engine = machine.engine()
    first = engine.transfer(SOURCE_ID, "codex")
    with Path(first.target_path).open("rb"):
        report = engine.transfer(SOURCE_ID, "codex", replace=True)
    assert report.earlier_copy is not None
    assert (report.earlier_copy.state, report.earlier_copy.note) == ("kept", "is open in Codex")
    assert Path(first.target_path).is_file()


def test_replace_leaves_a_copy_alone_that_a_running_claude_names(machine: _Machine) -> None:
    engine = machine.engine()
    first = engine.transfer(SOURCE_ID, "claude")
    running = machine.root / "CLAUDE_CONFIG_DIR" / "sessions" / "4242.json"
    running.parent.mkdir()
    running.write_text(json.dumps({"pid": 4242, "sessionId": first.target_session_id}), encoding="utf-8")
    report = engine.transfer(SOURCE_ID, "claude", replace=True)
    assert report.earlier_copy is not None
    assert (report.earlier_copy.state, report.earlier_copy.note) == ("kept", "is open in Claude Code")


def test_replace_takes_the_copy_of_the_same_turns_in_the_same_folder_alone(machine: _Machine) -> None:
    engine = machine.engine()
    machine.work()
    machine.work()
    other = machine.root / "other"
    other.mkdir()
    whole = engine.transfer(SOURCE_ID, "codex")
    branch = engine.transfer(SOURCE_ID, "codex", turns=(1, 2))
    elsewhere = engine.transfer(SOURCE_ID, "codex", cwd_override=str(other))
    new_branch = engine.transfer(SOURCE_ID, "codex", turns=(1, 2), replace=True)
    kept = {whole.target_session_id, elsewhere.target_session_id, new_branch.target_session_id}
    assert machine.ids(engine, "codex") == kept
    assert new_branch.earlier_copy is not None
    assert new_branch.earlier_copy.session_id == branch.target_session_id


def test_dry_run_and_a_plain_transfer_replace_nothing(machine: _Machine) -> None:
    engine = machine.engine()
    assert engine.transfer(SOURCE_ID, "codex", replace=True).earlier_copy == engine.transfer(
        SOURCE_ID, "claude", replace=True, dry_run=True
    ).earlier_copy
    first = machine.ids(engine, "codex")
    planned = engine.transfer(SOURCE_ID, "codex", replace=True, dry_run=True).earlier_copy
    assert planned is not None
    assert (planned.state, {planned.session_id}) == ("planned", first)
    assert engine.transfer(SOURCE_ID, "codex").earlier_copy is None
    assert len(machine.ids(engine, "codex")) == 2


def test_copy_that_cannot_be_removed_is_named_with_its_backup(machine: _Machine) -> None:
    engine = machine.engine()
    first = engine.transfer(SOURCE_ID, "opencode")
    machine.bridge.refuses = True
    copy = engine.transfer(SOURCE_ID, "opencode", replace=True).earlier_copy
    assert copy is not None
    assert (copy.state, copy.session_id) == ("kept", first.target_session_id)
    assert "could not be removed" in (copy.note or "")
    assert Path(copy.backup_path or "").is_file()


def _put_backup(machine: _Machine, name: str, days: int, source: str = "s") -> Path:
    store = FolderUpkeepStore(machine.data)
    path = Path(store.backup_path(name))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 10)
    made = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    store.record_backup(
        BackupRecord(file_name=name, source_harness="claude", source_session_id=source, target_harness="codex",
                     target_session_id=name, made_at=made)
    )
    return path


def test_clean_deletes_backups_past_their_days_and_nothing_that_is_not_on_record(machine: _Machine) -> None:
    old, middle, last = (_put_backup(machine, f"{days}.rehitch", days) for days in (50, 31, 29))
    lonely, ancient = _put_backup(machine, "lonely.rehitch", 89, "t"), _put_backup(machine, "ancient.rehitch", 91, "u")
    stranger = machine.data / "backups" / "stranger.rehitch"
    stranger.write_bytes(b"y")
    engine = machine.engine()
    listed = engine.clean()
    assert {Path(file.path) for file in listed.removable} == {old, middle, ancient}
    assert old.is_file()
    done = engine.clean(delete=True)
    assert (done.deleted, len(done.removable), {Path(file.path) for file in done.kept}) == (True, 3, {last, lonely})
    assert {path.name for path in (machine.data / "backups").glob("*.rehitch")} == {last.name, lonely.name, stranger.name}


def test_days_a_backup_is_kept_are_settings(machine: _Machine) -> None:
    for days in (5, 3, 1):
        _put_backup(machine, f"{days}.rehitch", days)
    removable = machine.engine(RehitchConfig(backup_days=2, last_backup_days=4)).clean().removable
    assert {Path(file.path).name for file in removable} == {"5.rehitch", "3.rehitch"}


@pytest.mark.parametrize("target", HARNESS_IDS)
def test_clean_keeps_an_archive_as_long_as_a_session_or_a_backup_names_it(machine: _Machine, target: HarnessId) -> None:
    engine = machine.engine()
    for _ in range(12):
        machine.work()
    made = engine.transfer(SOURCE_ID, target, max_tokens=40)
    archive = Path(made.archive_path or "")
    assert archive.is_file()
    unused = archive.with_name("gone-overflow.md")
    unused.write_text("old", encoding="utf-8")
    fresh = archive.with_name("fresh-overflow.md")
    fresh.write_text("new", encoding="utf-8")
    long_ago = (datetime.now(UTC) - timedelta(days=3)).timestamp()
    for path in (archive, unused):
        os.utime(path, (long_ago, long_ago))
    assert [Path(file.path) for file in engine.clean(delete=True).removable] == [unused]
    assert (archive.is_file(), fresh.is_file()) == (True, True)
    engine.transfer(SOURCE_ID, target, replace=True)
    assert engine.clean().removable == ()


def test_clean_keeps_every_archive_when_a_store_cannot_be_searched(machine: _Machine) -> None:
    archive = machine.data / "archives" / "a-overflow.md"
    archive.parent.mkdir(parents=True)
    archive.write_text("old", encoding="utf-8")
    os.utime(archive, (0, 0))
    machine.database.write_bytes(b"not a database" * 100)
    report = machine.engine().clean(delete=True)
    assert (report.removable, archive.is_file(), len(report.notes)) == ((), True, 1)


@pytest.mark.parametrize(
    ("target", "name"),
    [("claude", "Claude Code"), ("codex", "Codex"), ("antigravity", "Antigravity"), ("opencode", "OpenCode")],
)
def test_replace_leaves_a_copy_alone_that_a_running_command_names(machine: _Machine, target: HarnessId, name: str) -> None:
    engine = machine.engine()
    first = engine.transfer(SOURCE_ID, target)
    command = [sys.executable, "-c", "import sys; sys.stdin.read()", first.target_session_id]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as program:  # noqa: S603  # this interpreter, without a shell
        copy = engine.transfer(SOURCE_ID, target, replace=True).earlier_copy
        program.communicate()
    assert copy is not None
    assert (copy.state, copy.session_id, copy.note) == ("kept", first.target_session_id, f"is open in {name}")
