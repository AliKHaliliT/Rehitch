import json
import shutil
from pathlib import Path

from rehitch.adapters.filesystem import resolve_paths
from rehitch.adapters.harnesses.opencode import IOpenCodeCliBridge, OpenCodeAdapter
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import TargetConflictError, VerificationFailedError
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget
from rehitch.facade.cli import main as cli_main
from rehitch.facade.engine import RehitchEngine, RehitchEngineBuilder

FIXTURES_ROOT = Path(__file__).resolve().parents[4] / "fixtures"


class _SilentOpenCodeBridge(IOpenCodeCliBridge):
    def detect_version(self) -> str | None:
        return None

    def import_bundle(self, bundle_path: Path) -> None:
        _ = bundle_path

    def export_bundle(self, session_id: str) -> str:
        return session_id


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
