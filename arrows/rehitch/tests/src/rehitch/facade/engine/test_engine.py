import shutil
from pathlib import Path

from rehitch.adapters.filesystem import resolve_paths
from rehitch.adapters.harnesses.opencode import IOpenCodeCliBridge, OpenCodeAdapter
from rehitch.core.config import RehitchConfig
from rehitch.facade.engine import RehitchEngine, RehitchEngineBuilder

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


def _build_test_engine(tmp_path: Path) -> RehitchEngine:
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
    return (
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
        .build()
    )


def test_engine_providers_inspect_transfer_catalog_and_init(tmp_path: Path) -> None:
    engine = _build_test_engine(tmp_path)

    providers = engine.providers()
    assert {p.harness for p in providers} == {"claude", "codex", "antigravity", "opencode"}

    sessions = engine.list_sessions(include_subagents=False)
    assert len(sessions) >= 3

    inspected = engine.inspect("11111111-1111-4111-8111-111111111111", verbose=True)
    assert inspected.harness == "claude"
    assert inspected.needs_boundary_trim is True
    assert inspected.preview_events

    refreshed = engine.refresh_catalog()
    assert refreshed["claude"] >= 1
    found = engine.search_catalog(query="Lock Claude", harness="claude")
    assert [row.session_id for row in found] == ["11111111-1111-4111-8111-111111111111"]

    report = engine.transfer(
        "11111111-1111-4111-8111-111111111111",
        "codex",
        exclude_current_turn=True,
        sync_memories=True,
    )
    assert report.verification.verified is True
    assert report.resume_command.startswith("codex resume ")

    skill_report = engine.init_skills(dry_run=False)
    assert len(skill_report.actions) == 4
    assert all(act.status == "installed" for act in skill_report.actions)


def test_builder_rejects_invalid_port_injections_at_wiring_time() -> None:
    import pytest

    builder = RehitchEngineBuilder()
    with pytest.raises(TypeError):
        builder.with_config("not-a-config")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        builder.with_paths("not-paths")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        builder.with_adapter("not-an-adapter")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        builder.with_catalog_store("not-a-store")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        builder.with_skill_installer("not-an-installer")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        builder.with_bundle_store("not-a-bundle-store")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        builder.with_workspace_resolver("not-a-resolver")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        builder.with_native_packer("not-a-packer")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        builder.with_entry_points("yes")  # type: ignore[arg-type]


def test_top_level_exports_and_builder_antigravity_store_paths(tmp_path: Path) -> None:
    import rehitch

    assert rehitch.RehitchPaths is not None
    assert issubclass(rehitch.TurnBoundaryError, rehitch.RehitchError)
    assert issubclass(rehitch.VerificationFailedError, rehitch.RehitchError)
    assert issubclass(rehitch.WorkspaceResolutionError, rehitch.RehitchError)
    assert rehitch.ExportReport is not None
    assert rehitch.ImportReport is not None
    assert rehitch.BundleInspectReport is not None

    engine = _build_test_engine(tmp_path)
    agy_status = next(p for p in engine.providers() if p.harness == "antigravity")
    assert str(tmp_path / "gemini" / "antigravity-cli") in agy_status.store_path
    assert str(tmp_path / "gemini" / "antigravity") in agy_status.store_path

