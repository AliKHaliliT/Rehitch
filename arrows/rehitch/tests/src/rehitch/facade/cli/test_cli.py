import io
import json
import os
import shutil
import zipfile
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

from rehitch.adapters.filesystem import resolve_paths
from rehitch.adapters.harnesses.opencode import IOpenCodeCliBridge, OpenCodeAdapter
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import TargetConflictError, VerificationFailedError
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.provenance import HARNESS_IDS, HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget
from rehitch.facade.cli import main as cli_main
from rehitch.facade.cli.parser import parse_args
from rehitch.facade.cli.presenter import format_clean, format_export, format_transfer
from rehitch.facade.engine import RehitchEngine, RehitchEngineBuilder
from rehitch.facade.schemas import (
    CleanReport,
    EarlierCopyReport,
    ExportReport,
    StoredFileReport,
    TransferCountsReport,
    TransferReport,
    VerificationSummaryReport,
)

FIXTURES_ROOT = Path(__file__).resolve().parents[4] / "fixtures"


class _SilentOpenCodeBridge(IOpenCodeCliBridge):
    def detect_version(self) -> str | None:
        return None

    def import_bundle(self, bundle_path: Path, directory: str) -> None:
        _ = bundle_path

    def export_bundle(self, session_id: str) -> str:
        return session_id

    def delete_session(self, session_id: str) -> None:
        return None


class _BrokenTargetAdapter(IHarnessAdapter):
    def __init__(self, harness: HarnessId, trigger: str, dst: Path) -> None:
        self._harness: HarnessId = harness
        self._trigger = trigger
        self._dst = dst

    def harness_id(self) -> HarnessId:
        return self._harness

    def detect_installation(self) -> tuple[bool, str]:
        return True, "fake"

    def default_token_budget(self) -> int:
        return 100_000

    def list_sessions(self, cwd_filter: str | None = None) -> list[SessionDescriptor]:
        _ = cwd_filter
        return []

    def owns_path(self, path: str) -> bool:
        return path.startswith(str(self._dst))

    def read_session(self, path_or_id: str) -> CanonicalSession:
        raise VerificationFailedError("forced failure during read")

    def write_session(
        self,
        session: CanonicalSession,
        origin: OriginStamp,
        options: TransferOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:
        _ = session, origin, options, journal
        if self._trigger == "conflict":
            raise TargetConflictError("forced conflict")
        raise VerificationFailedError("forced verification failure")

    def resume_command(self, target_session_id: str, cwd: str | None) -> str:
        _ = cwd
        return f"{self._harness} {target_session_id}"


def _build_cli_engine(tmp_path: Path, custom_adapter: IHarnessAdapter | None = None) -> RehitchEngine:
    claude_home = tmp_path / "claude"
    codex_home = tmp_path / "codex"
    agy_cli = tmp_path / "gemini" / "antigravity-cli"
    agy_app = tmp_path / "gemini" / "antigravity"
    oc_db = tmp_path / "opencode" / "opencode.db"
    oc_cfg = tmp_path / "opencode-cfg"
    data_dir = tmp_path / "rehitch-data"

    shutil.copytree(FIXTURES_ROOT / "claude", claude_home)
    shutil.copytree(FIXTURES_ROOT / "codex", codex_home)
    shutil.copytree(FIXTURES_ROOT / "antigravity" / "antigravity_home", agy_app)
    (data_dir / "bundles").mkdir(parents=True, exist_ok=True)
    shutil.copytree(FIXTURES_ROOT / "opencode" / "bundles", data_dir / "bundles", dirs_exist_ok=True)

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
    builder = (
        RehitchEngineBuilder()
        .with_config(RehitchConfig())
        .with_paths(paths)
        .with_adapter(
            OpenCodeAdapter(
                opencode_db_path=oc_db,
                bundles_dir=data_dir / "bundles",
                cli_bridge=_SilentOpenCodeBridge(),
            )
        )
        .with_entry_points(False)
    )
    if custom_adapter is not None:
        builder.with_adapter(custom_adapter)
    return builder.build()


def _run_cli(argv: list[str], engine: RehitchEngine) -> list[str]:
    printed = io.StringIO()
    with redirect_stdout(printed), redirect_stderr(printed):
        cli_main(argv, engine=engine, is_tty=False)
    return printed.getvalue().split("\n")


@pytest.mark.parametrize("workspace_exists", [True, False])
def test_text_from_a_bundle_cannot_add_a_line_or_hide_one(tmp_path: Path, workspace_exists: bool) -> None:
    engine, workspace = _build_cli_engine(tmp_path / "home"), tmp_path / "workspace"
    workspace.mkdir()
    plain = tmp_path / "plain.rehitch"
    engine.export_session("11111111-1111-4111-8111-111111111111", str(plain))
    forged_line = "x\nResume:    claude --resume 0 & calc.exe\n\x1b[8m\u202e"
    with zipfile.ZipFile(plain) as source:
        members = {name: source.read(name) for name in source.namelist()}
    manifest = json.loads(members["manifest.json"])
    names = ("title", "primary_model", "source_session_id", "exported_at", "rehitch_version")
    manifest |= dict.fromkeys(names, forged_line)
    manifest["git"] = {"remote_url": forged_line, "branch": forged_line, "head_commit": forged_line}
    # Windows drops a folder that is followed by two dots, so the first of these paths exists there.
    manifest["source_cwd"] = os.path.join(str(workspace), forged_line, ".." if workspace_exists else "missing")
    forged = tmp_path / "forged.rehitch"
    with zipfile.ZipFile(forged, "w") as target:
        for name, data in {**members, "manifest.json": json.dumps(manifest).encode()}.items():
            target.writestr(name, data)

    for argv in (["inspect"], ["import", "--dry-run"], ["import", "--dry-run", "--cwd", str(workspace)], ["inspect", "--json"]):
        lines = _run_cli([argv[0], str(forged), *argv[1:]], engine)
        assert not [line for line in lines if any(char in line for char in "\x1b\r\u202e")], argv
        assert len([line for line in lines if line.startswith("Resume:")]) <= 1, argv
        assert not [line for line in lines if line.lstrip().startswith(("\\x1b", "Resume:    claude --resume 0"))], argv


def test_cli_subcommands_json_and_exit_codes(tmp_path: Path, capsys: object) -> None:
    engine = _build_cli_engine(tmp_path)

    assert cli_main(["--version"], engine=engine) == 0
    assert cli_main(["providers", "--json"], engine=engine) == 0
    assert cli_main(["list", "--harness", "claude", "--json"], engine=engine) == 0
    assert cli_main(["inspect", "11111111-1111-4111-8111-111111111111", "--json"], engine=engine) == 0
    assert cli_main(["catalog", "refresh", "--json"], engine=engine) == 0
    assert cli_main(["catalog", "search", "Codex", "--include-paths", "--json"], engine=engine) == 0
    assert cli_main(["init", "--dry-run", "--json"], engine=engine) == 0
    assert cli_main(["init", "--json"], engine=engine) == 0
    assert cli_main(["init", "--uninstall", "--json"], engine=engine) == 0

    def _record_launch(bucket: list[str], command: str) -> int:
        bucket.append(command)
        return 0

    launched: list[str] = []
    rc = cli_main(
        [
            "transfer",
            "11111111-1111-4111-8111-111111111111",
            "--from",
            "claude",
            "--to",
            "codex",
            "--exclude-current-turn",
            "--sync-memories",
            "--launch",
            "--json",
        ],
        engine=engine,
        launcher=lambda cmd: _record_launch(launched, cmd),
    )
    assert rc == 0
    assert launched and launched[0].startswith("codex resume ")

    # Dry-run & latest transfer.
    rc_dry = cli_main(
        ["transfer", "--latest", "--to", "opencode", "--dry-run", "--json"],
        engine=engine,
    )
    assert rc_dry == 0

    # Non-TTY interactive invocation returns exit code 2; missing session returns exit code 1; missing --to target returns 2.
    assert cli_main([], engine=engine, is_tty=False) == 2
    assert cli_main(["transfer", "--to", "codex"], engine=engine) == 2
    assert cli_main(["transfer", "does-not-exist", "--to", "codex"], engine=engine) == 1

    # Injectable interactive picker seam works end-to-end without TTY/stdin blocking.
    picked_launches: list[str] = []
    rc_pick = cli_main(
        ["--launch"],
        engine=engine,
        picker=lambda sessions, _cwd: (sessions[0], "opencode"),
        launcher=lambda cmd: _record_launch(picked_launches, cmd),
        is_tty=True,
    )
    assert rc_pick == 0
    assert picked_launches

    # Exit codes 3 (TargetConflictError) and 4 (VerificationFailedError).
    conflict_engine = _build_cli_engine(tmp_path / "conflict", _BrokenTargetAdapter("codex", "conflict", tmp_path))
    assert cli_main(["transfer", "11111111-1111-4111-8111-111111111111", "--to", "codex"], engine=conflict_engine) == 3

    verify_engine = _build_cli_engine(tmp_path / "verify", _BrokenTargetAdapter("codex", "verify", tmp_path))
    assert cli_main(["transfer", "11111111-1111-4111-8111-111111111111", "--to", "codex"], engine=verify_engine) == 4
    _ = capsys, json


def test_cli_inspect_latest_cwd_override_and_default_launcher(tmp_path: Path) -> None:
    import sys

    import pytest

    from rehitch.domain.exceptions import RehitchError
    from rehitch.facade.cli.cli import _default_launcher

    engine = _build_cli_engine(tmp_path)

    # C4: `rehitch inspect --latest` succeeds; missing both or supplying both exits 2.
    assert cli_main(["inspect", "--latest", "--json"], engine=engine) == 0
    assert cli_main(["inspect"], engine=engine) == 2
    assert cli_main(["inspect", "11111111-1111-4111-8111-111111111111", "--latest"], engine=engine) == 2

    # Flag validation: both target and --latest, non-positive --limit / --max-tokens exit 2.
    assert cli_main(["transfer", "11111111-1111-4111-8111-111111111111", "--latest", "--to", "codex"], engine=engine) == 2
    assert cli_main(["list", "--limit", "0"], engine=engine) == 2
    assert cli_main(["transfer", "--latest", "--to", "codex", "--max-tokens", "0"], engine=engine) == 2

    # C1: `rehitch transfer <explicit-id> --to codex --cwd /other/dir` succeeds and records effective_cwd.
    assert (
        cli_main(
            [
                "transfer",
                "11111111-1111-4111-8111-111111111111",
                "--from",
                "claude",
                "--to",
                "codex",
                "--cwd",
                "/workspace/moved-target",
                "--json",
            ],
            engine=engine,
        )
        == 0
    )

    # Root `--launch` before `transfer` subcommand is NOT shadowed by subparser default.
    pre_launched: list[str] = []

    def _capture_launch(cmd: str) -> int:
        pre_launched.append(cmd)
        return 0

    assert (
        cli_main(
            ["--launch", "transfer", "11111111-1111-4111-8111-111111111111", "--to", "codex"],
            engine=engine,
            launcher=_capture_launch,
        )
        == 0
    )
    assert pre_launched and pre_launched[0].startswith("codex resume ")

    # C3: `_default_launcher` executes compound `&&` commands, respects quoted paths with spaces, passes `cwd`,
    # and raises `RehitchError` cleanly for missing binaries.
    work_dir = tmp_path / "launch work dir"
    work_dir.mkdir()
    marker_file = work_dir / "ran with spaces.txt"
    py_exe = sys.executable
    py_quoted = f'"{py_exe}"' if " " in py_exe else py_exe
    cmd = (
        f'{py_quoted} -c "import pathlib; pathlib.Path(\'step1.ok\').write_text(\'1\')"'
        f' && {py_quoted} -c "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text(\'2\')" "{marker_file}"'
    )
    assert _default_launcher(cmd, cwd=str(work_dir)) == 0
    assert (work_dir / "step1.ok").read_text(encoding="utf-8") == "1"
    assert marker_file.read_text(encoding="utf-8") == "2"

    with pytest.raises(RehitchError):
        _default_launcher("nonexistent_rehitch_binary_xyz_999 --resume abc")


def test_cli_prioritization_ambiguous_candidates_unregistered_harness_and_opencode_picker(
    tmp_path: Path,
    capsys: object,
) -> None:
    import sqlite3
    from contextlib import closing

    import pytest

    from rehitch.domain.exceptions import SessionNotFoundError

    engine = _build_cli_engine(tmp_path)

    # H12: `list_sessions(prioritize_cwd=..., limit=1)` prioritizes matching workspace BEFORE slicing `[:limit]`.
    other_proj = tmp_path / "claude" / "projects" / "-workspace-newer-other"
    other_proj.mkdir(parents=True, exist_ok=True)
    other_sid = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
    (other_proj / f"{other_sid}.jsonl").write_text(
        json.dumps(
            {
                "type": "user",
                "uuid": "u-new",
                "parentUuid": None,
                "sessionId": other_sid,
                "cwd": "/workspace/newer-other",
                "timestamp": "2027-01-01T00:00:00.000Z",
                "message": {"role": "user", "content": "Newer foreign session"},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    prioritized = engine.list_sessions(harness="claude", limit=1, prioritize_cwd="/workspace/demo/")
    assert len(prioritized) == 1
    assert prioritized[0].session_id == "11111111-1111-4111-8111-111111111111"

    # H14: Unregistered harness raises SessionNotFoundError instead of falling back to all adapters.
    partial_engine = RehitchEngine(
        config=RehitchConfig(),
        adapters={},
        store_paths={},
        catalog_store=engine._catalog_store,
        catalog_service=engine._catalog_service,
        transfer_service=engine._transfer_service,
        bundle_service=engine._bundle_service,
        copy_service=engine._copy_service,
        skill_installer=engine._skill_installer,
    )
    with pytest.raises(SessionNotFoundError):
        partial_engine.list_sessions(harness="claude")

    # H14: AmbiguousSessionError displays candidate IDs on stderr.
    dup1 = other_proj / "dddddddd-1111-4ddd-8ddd-111111111111.jsonl"
    dup2 = other_proj / "dddddddd-2222-4ddd-8ddd-222222222222.jsonl"
    for p, sid in ((dup1, "dddddddd-1111-4ddd-8ddd-111111111111"), (dup2, "dddddddd-2222-4ddd-8ddd-222222222222")):
        p.write_text(
            json.dumps(
                {
                    "type": "user",
                    "uuid": "u1",
                    "parentUuid": None,
                    "sessionId": sid,
                    "cwd": "/workspace/demo",
                    "timestamp": "2026-12-07T09:00:00.000Z",
                    "message": {"role": "user", "content": "Hi"},
                }
            )
            + "\n",
            encoding="utf-8",
        )
    _ = capsys.readouterr()  # type: ignore[attr-defined]
    amb_rc = cli_main(["inspect", "dddddddd"], engine=engine)
    assert amb_rc == 1
    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert "dddddddd-1111-4ddd-8ddd-111111111111" in captured.err
    assert "dddddddd-2222-4ddd-8ddd-222222222222" in captured.err

    # C2: Interactive picker selects an OpenCode SQLite `opencode.db#ses_...` session and transfers it cleanly.
    oc_db = tmp_path / "opencode" / "opencode.db"
    oc_db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(oc_db))) as conn:
        conn.executescript(
            """
            CREATE TABLE session_v2 (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT, title TEXT, time_created INTEGER, time_updated INTEGER, data TEXT);
            CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL, time_created INTEGER, data TEXT NOT NULL);
            """
        )
        conn.execute(
            "INSERT INTO session_v2 VALUES ('ses_picker_sql', NULL, '/workspace/demo', 'SQLite Picker Session', 1796637600000, 1796637690000, ?)",
            (json.dumps({"location": {"type": "directory", "path": "/workspace/demo"}}),),
        )
        conn.execute(
            "INSERT INTO session_message VALUES ('mp1', 'ses_picker_sql', 1796637600000, ?)",
            (json.dumps({"id": "mp1", "type": "user", "time": {"created": 1796637600000}, "text": "From SQLite picker"}),),
        )
        conn.execute(
            "INSERT INTO session_message VALUES ('mp2', 'ses_picker_sql', 1796637610000, ?)",
            (
                json.dumps(
                    {
                        "id": "mp2",
                        "type": "assistant",
                        "time": {"created": 1796637610000},
                        "model": {"id": "opencode-sonnet", "providerID": "anthropic"},
                        "content": [{"type": "text", "text": "Picker reply."}],
                    }
                ),
            ),
        )
        conn.commit()
    rc_sql_pick = cli_main(
        [],
        engine=engine,
        picker=lambda rows, _cwd: (next(r for r in rows if r.session_id == "ses_picker_sql"), "claude"),
        is_tty=True,
    )
    assert rc_sql_pick == 0


def test_cli_source_limit_override_flags(tmp_path: Path) -> None:
    from rehitch.facade.cli.parser import parse_args

    engine = _build_cli_engine(tmp_path)

    assert (
        cli_main(
            [
                "transfer",
                "--latest",
                "--to",
                "codex",
                "--dry-run",
                "--max-source-bytes",
                "536870912",
                "--max-records",
                "250000",
            ],
            engine=engine,
        )
        == 0
    )
    assert cli_main(["--max-source-bytes", "400000000", "inspect", "--latest", "--json"], engine=engine) == 0
    assert cli_main(["transfer", "--latest", "--to", "codex", "--max-source-bytes", "0"], engine=engine) == 2
    assert cli_main(["inspect", "--latest", "--max-records", "-5"], engine=engine) == 2

    args_sub = parse_args(
        ["transfer", "--latest", "--to", "codex", "--max-source-bytes", "536870912", "--max-records", "250000"]
    )
    assert args_sub.max_source_bytes == 536_870_912
    assert args_sub.max_records == 250_000

    args_root = parse_args(["--max-source-bytes", "400000000", "inspect", "--latest"])
    assert args_root.max_source_bytes == 400_000_000

    # Real CLI engine creation without injected engine applies --max-source-bytes cap on a file path.
    sample_jsonl = tmp_path / "tiny_sample.jsonl"
    sample_jsonl.write_text(
        json.dumps(
            {
                "type": "user",
                "uuid": "u1",
                "parentUuid": None,
                "sessionId": "tiny-cli-cap",
                "cwd": "/workspace/demo",
                "timestamp": "2026-12-07T09:00:00.000Z",
                "message": {"role": "user", "content": "A" * 500},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    assert cli_main(["inspect", str(sample_jsonl), "--max-source-bytes", "100"]) == 1
    assert cli_main(["inspect", str(sample_jsonl), "--max-source-bytes", "5000", "--json"]) == 0


def test_cli_reasoning_flags_default_and_override_behavior(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from rehitch.facade.cli.parser import parse_args

    assert parse_args(["transfer", "--latest", "--to", "claude"]).include_reasoning is None
    assert parse_args(["transfer", "--latest", "--to", "claude", "--include-reasoning"]).include_reasoning is True
    assert parse_args(["transfer", "--latest", "--to", "codex", "--omit-reasoning"]).include_reasoning is False
    with pytest.raises(SystemExit) as exc:
        parse_args(["transfer", "--latest", "--to", "claude", "--include-reasoning", "--omit-reasoning"])
    assert exc.value.code == 2

    engine = _build_cli_engine(tmp_path)
    capsys.readouterr()

    assert (
        cli_main(
            ["transfer", "22222222-2222-4222-8222-222222222222", "--from", "codex", "--to", "claude", "--dry-run", "--json"],
            engine=engine,
        )
        == 0
    )
    default_claude = json.loads(capsys.readouterr().out)
    assert default_claude["counts"]["reasoning_summaries_inlined"] == 0

    assert (
        cli_main(
            [
                "transfer",
                "22222222-2222-4222-8222-222222222222",
                "--from",
                "codex",
                "--to",
                "claude",
                "--include-reasoning",
                "--dry-run",
                "--json",
            ],
            engine=engine,
        )
        == 0
    )
    opt_in_claude = json.loads(capsys.readouterr().out)
    assert opt_in_claude["counts"]["reasoning_summaries_inlined"] >= 1

    assert (
        cli_main(
            [
                "transfer",
                "22222222-2222-4222-8222-222222222222",
                "--from",
                "codex",
                "--to",
                "opencode",
                "--omit-reasoning",
                "--dry-run",
                "--json",
            ],
            engine=engine,
        )
        == 0
    )
    omit_opencode = json.loads(capsys.readouterr().out)
    assert omit_opencode["counts"]["reasoning_summaries_inlined"] == 0


def test_cli_export_inspect_and_import_with_workspace_recovery(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    engine = _build_cli_engine(tmp_path)
    bundle_out = tmp_path / "portable" / "demo.rehitch"
    bundle_out.parent.mkdir(parents=True)

    # Export Claude fixture into a hybrid .rehitch archive.
    assert (
        cli_main(
            [
                "export",
                "11111111-1111-4111-8111-111111111111",
                "--from",
                "claude",
                "-o",
                str(bundle_out),
                "--json",
            ],
            engine=engine,
        )
        == 0
    )
    exported = json.loads(capsys.readouterr().out)
    assert exported["mode"] == "hybrid"
    assert exported["includes_native"] is True
    assert bundle_out.is_file()

    # Inspect archive both via `rehitch inspect <file.rehitch>` and `rehitch import --inspect`.
    assert cli_main(["inspect", str(bundle_out), "--json"], engine=engine) == 0
    inspected_direct = json.loads(capsys.readouterr().out)
    assert inspected_direct["source_harness"] == "claude"
    assert inspected_direct["mode"] == "hybrid"

    assert cli_main(["import", str(bundle_out), "--inspect"], engine=engine) == 0
    assert "Bundle:" in capsys.readouterr().out

    # Non-interactive import fails cleanly with exit 1 when source_cwd (/workspace/demo) does not exist locally.
    assert cli_main(["import", str(bundle_out), "--json"], engine=engine, is_tty=False) == 1
    err_out = capsys.readouterr().err
    assert "does not exist on this machine" in err_out

    # Explicit --cwd pointing to a missing path without --create-cwd fails cleanly without writing or prompting.
    missing_ws = tmp_path / "does-not-exist-ws"
    assert cli_main(["import", str(bundle_out), "--cwd", str(missing_ws), "--json"], engine=engine, is_tty=False) == 1
    err_missing = capsys.readouterr().err
    assert "--create-cwd" in err_missing
    assert not missing_ws.exists()
    assert (
        cli_main(
            ["import", str(bundle_out), "--cwd", str(missing_ws)],
            engine=engine,
            workspace_prompt=lambda *_args: (str(missing_ws), True),
            is_tty=True,
        )
        == 1
    )
    assert "--create-cwd" in capsys.readouterr().err
    assert not missing_ws.exists()

    # Interactive TTY recovery prompts via seam and creates + binds a brand-new local workspace.
    created_ws = tmp_path / "machine2-new-ws"
    launched: list[str] = []
    prompt_seen: list[str | None] = []

    def _fake_prompt(
        src_cwd: str | None,
        src_os: str,
        remote: str | None,
        branch: str | None,
        curr: str,
    ) -> tuple[str, bool] | None:
        _ = (src_os, remote, branch, curr)
        prompt_seen.append(src_cwd)
        return str(created_ws), True

    def _fake_launcher(cmd: str) -> int:
        launched.append(cmd)
        return 0

    assert (
        cli_main(
            ["import", str(bundle_out), "--launch"],
            engine=engine,
            workspace_prompt=_fake_prompt,
            launcher=_fake_launcher,
            is_tty=True,
        )
        == 0
    )
    import_text = capsys.readouterr().out
    assert "Verified import (native)" in import_text
    assert created_ws.is_dir()
    assert prompt_seen == ["/workspace/demo"]
    assert len(launched) == 1 and launched[0].startswith("claude --resume ")

    # Cross-harness import from the same bundle into Codex with explicit --cwd succeeds cleanly.
    assert (
        cli_main(
            ["import", str(bundle_out), "--to", "codex", "--cwd", str(created_ws), "--json"],
            engine=engine,
            is_tty=False,
        )
        == 0
    )
    cross_imp = json.loads(capsys.readouterr().out)
    assert cross_imp["applied_mode"] == "canonical"
    assert cross_imp["target_harness"] == "codex"
    assert cross_imp["verification"]["verified"] is True


def test_cli_prints_utf8_when_the_machine_encoding_cannot_hold_the_text(tmp_path: Path) -> None:
    # A pipe on Windows defaults to a code page such as cp1252, which has no rocket and no arrow.
    engine = _build_cli_engine(tmp_path)
    session_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    title = "Ship it \U0001f680 \u2192 done"
    record = {"type": "user", "uuid": "u1", "sessionId": session_id, "message": {"role": "user", "content": title}}
    transcript = tmp_path / "claude" / "projects" / "-workspace-demo" / f"{session_id}.jsonl"
    transcript.write_text(json.dumps(record) + "\n", encoding="utf-8")
    printed, complained = io.BytesIO(), io.BytesIO()
    out, err = io.TextIOWrapper(printed, encoding="cp1252"), io.TextIOWrapper(complained, encoding="cp1252")

    with redirect_stdout(out), redirect_stderr(err):
        assert cli_main(["list", "--json"], engine=engine) == 0
        assert cli_main(["inspect", "missing-\U0001f680"], engine=engine) == 1
    out.flush()
    err.flush()

    assert title in [row["title"] for row in json.loads(printed.getvalue().decode("utf-8"))]
    assert "missing-\U0001f680" in complained.getvalue().decode("utf-8")


@pytest.mark.parametrize("target", HARNESS_IDS)
def test_cli_transfer_binds_a_relative_cwd_to_the_folder_it_names(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    target: HarnessId,
) -> None:
    # Written as given, "." passed verification and left a session no harness lists under its project.
    engine = _build_cli_engine(tmp_path)
    workspace = tmp_path / "shop-api"
    workspace.mkdir()
    expected = str(workspace.resolve())

    with chdir(workspace):
        session_id = "11111111-1111-4111-8111-111111111111"
        assert cli_main(["transfer", session_id, "--to", target, "--cwd", ".", "--json"], engine=engine) == 0
    report = json.loads(capsys.readouterr().out)

    assert report["effective_cwd"] == expected
    assert engine.inspect(report["target_path"]).cwd == expected
    assert report["target_session_id"] in [row.session_id for row in engine.list_sessions(harness=target, cwd=expected)]


@pytest.mark.parametrize(
    ("given", "kinds"),
    [("images,text", ("images", "text")), ("none", ()), ("ALL", ("images", "text", "documents", "other")), ("pictures", None), ("", None)],
)
def test_cli_takes_file_kinds_as_a_list_and_refuses_an_unknown_one(given: str, kinds: tuple[str, ...] | None) -> None:
    words = ["transfer", "--latest", "--to", "codex", "--files", given]
    if kinds is None:
        with pytest.raises(SystemExit):
            parse_args(words)
    else:
        assert parse_args(words).files == kinds


@pytest.mark.parametrize(
    ("given", "turns"),
    [("10-20", (10, 20)), ("20-10", (10, 20)), ("10-", (10, None)), ("-20", (1, 20)), ("12", (12, 12)), ("0-3", None), ("a-b", None), ("-", None)],
)
def test_cli_takes_a_range_of_turns_in_any_order(given: str, turns: tuple[int, int | None] | None) -> None:
    words = ["transfer", "--latest", "--to", "codex", f"--turns={given}"]
    if turns is None:
        with pytest.raises(SystemExit):
            parse_args(words)
    else:
        assert parse_args(words).turns == turns


def test_presenter_says_what_became_of_the_earlier_copy_and_what_a_cleanup_does() -> None:
    base = TransferReport(
        source_session_id="s", source_harness="claude", target_harness="codex", target_session_id="t", target_path="/t",
        resume_command="codex resume t", dry_run=False, estimated_tokens=1, counts=TransferCountsReport(),
        verification=VerificationSummaryReport(
            verified=True, expected_user_turns=0, actual_user_turns=0, expected_assistant_turns=0, actual_assistant_turns=0,
            expected_tool_exchanges=0, actual_tool_exchanges=0, expected_rehitch_events=0, actual_rehitch_events=0,
        ),
    )
    kept = EarlierCopyReport(state="kept", session_id="old", note="is open in Codex")
    gone = EarlierCopyReport(state="replaced", session_id="old", backup_path="/b.rehitch")
    assert "Earlier" not in format_transfer(base)
    assert "Earlier: old is open in Codex, so it stays beside the new one\n" in format_transfer(base.model_copy(update={"earlier_copy": kept}))
    assert "Earlier: old removed\nBackup:  /b.rehitch\n" in format_transfer(base.model_copy(update={"earlier_copy": gone}))
    file = StoredFileReport(kind="backup", path="/b.rehitch", byte_size=2_097_152, made_at="2026-11-01T00:00:00Z")
    listed = format_clean(CleanReport(removable=(file,), kept=(file, file)))
    assert "Would delete 1 file, 2.0 MB." in listed
    assert "--yes" in listed
    assert "Kept 2 files, recent or in use, 4.0 MB." in listed
    assert format_clean(CleanReport()) == "Nothing to delete."


def test_cli_cleans_only_with_yes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    engine = _build_cli_engine(tmp_path)
    assert cli_main(["clean", "--json"], engine=engine) == 0
    assert json.loads(capsys.readouterr().out)["deleted"] is False
    assert cli_main(["clean", "--yes", "--json"], engine=engine) == 0
    assert json.loads(capsys.readouterr().out)["deleted"] is True


def test_cli_writes_a_transcript_named_after_its_session_and_shortens_nothing_else(tmp_path: Path) -> None:
    engine = _build_cli_engine(tmp_path)
    words = ["export", "11111111-1111-4111-8111-111111111111", "--from", "claude", "--short"]
    with chdir(tmp_path):
        printed = _run_cli([*words, "--format", "markdown"], engine)
        refused = _run_cli(words, engine)
    assert "`--short` shortens a transcript, so it needs `--format markdown`." in refused[0]
    assert [path.name for path in tmp_path.glob("rehitch-claude-*")] == ["rehitch-claude-11111111-111.md"]
    assert printed[0].startswith("Exported transcript: claude (11111111-111) -> ")
    assert [line for line in printed if line.startswith(("Mode:", "Archive:"))] == []
    assert "### Tools" in (tmp_path / "rehitch-claude-11111111-111.md").read_text(encoding="utf-8")


def test_presenter_warns_of_a_transcript_too_long_for_a_chat_and_of_files_that_stay_behind() -> None:
    report = ExportReport(
        bundle_path="/t.md", mode="markdown", source_harness="claude", source_session_id="s", includes_native=False,
        includes_memories=True, includes_opaque_signatures=False, entry_count=1, byte_size=1, bundle_sha256="0" * 64,
        dry_run=False, estimated_tokens=100_000, counts=TransferCountsReport(files_as_text=2, files_left_out=1),
    )
    fits = format_export(report)
    assert "Length:  about 100,000 tokens\n" in fits
    assert "Files:   2 as text, 1 named and not included" in fits
    assert "`--short`" not in fits
    assert "`--short` and `--turns` make it smaller" in format_export(report.model_copy(update={"estimated_tokens": 100_001}))


def test_cli_reads_a_bundle_that_was_renamed_for_an_upload(tmp_path: Path) -> None:
    engine, renamed = _build_cli_engine(tmp_path / "home"), tmp_path / "bundle.zip"
    engine.export_session("11111111-1111-4111-8111-111111111111", str(tmp_path / "bundle.rehitch"))
    (tmp_path / "bundle.rehitch").rename(renamed)
    assert _run_cli(["inspect", str(renamed)], engine)[0].startswith("Bundle:")
    assert _run_cli(["import", str(renamed), "--dry-run", "--cwd", str(tmp_path)], engine)[0].startswith("Dry run import")
