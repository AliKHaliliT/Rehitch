from pathlib import Path

from rehitch.adapters.filesystem import resolve_paths
from rehitch.adapters.skills import REHITCH_SKILL_SENTINEL, RehitchSkillInstaller
from rehitch.domain.interfaces import ISkillInstaller


def test_skill_installer_respects_dry_run_and_unmanaged_sentinel(tmp_path: Path) -> None:
    paths = resolve_paths(
        {
            "REHITCH_DATA_HOME": str(tmp_path / "data"),
            "CLAUDE_CONFIG_DIR": str(tmp_path / "claude"),
            "CODEX_HOME": str(tmp_path / "codex"),
            "ANTIGRAVITY_CLI_HOME": str(tmp_path / "gemini" / "antigravity-cli"),
            "ANTIGRAVITY_HOME": str(tmp_path / "gemini" / "antigravity"),
            "OPENCODE_DB_PATH": str(tmp_path / "opencode" / "opencode.db"),
            "OPENCODE_CONFIG_DIR": str(tmp_path / "opencode-cfg"),
        }
    )
    installer = RehitchSkillInstaller(paths=paths)
    assert isinstance(installer, ISkillInstaller)

    # Pre-seed an unmanaged Codex skill file that must never be overwritten or deleted.
    unmanaged_codex = paths.codex_home / "skills" / "rehitch" / "SKILL.md"
    unmanaged_codex.parent.mkdir(parents=True, exist_ok=True)
    unmanaged_codex.write_text("# User Custom Skill\nDo not touch.\n", encoding="utf-8")

    dry_actions = {h: s for h, _, s in installer.install_all(dry_run=True)}
    assert dry_actions == {
        "claude": "would_install",
        "antigravity": "would_install",
        "codex": "skipped_unmanaged",
        "opencode": "would_install",
    }
    assert not (paths.claude_home / "skills" / "rehitch" / "SKILL.md").exists()

    live_actions = {h: s for h, _, s in installer.install_all(dry_run=False)}
    assert live_actions == {
        "claude": "installed",
        "antigravity": "installed",
        "codex": "skipped_unmanaged",
        "opencode": "installed",
    }
    for harness_name, skill_file in (
        ("claude", paths.claude_home / "skills" / "rehitch" / "SKILL.md"),
        ("antigravity", paths.antigravity_home.parent / "skills" / "rehitch" / "SKILL.md"),
        ("opencode", paths.opencode_config_dir / "skills" / "rehitch" / "SKILL.md"),
    ):
        text = skill_file.read_text(encoding="utf-8")
        assert "name: rehitch" in text
        assert REHITCH_SKILL_SENTINEL in text
        assert f"--from {harness_name}" in text
        assert "--exclude-current-turn" in text

    assert unmanaged_codex.read_text(encoding="utf-8") == "# User Custom Skill\nDo not touch.\n"

    idempotent = {h: s for h, _, s in installer.install_all(dry_run=False)}
    assert idempotent["claude"] == "unchanged"

    removed = {h: s for h, _, s in installer.uninstall_all(dry_run=False)}
    assert removed == {
        "claude": "removed",
        "antigravity": "removed",
        "codex": "skipped_unmanaged",
        "opencode": "removed",
    }
    assert unmanaged_codex.exists()
    assert not (paths.claude_home / "skills" / "rehitch" / "SKILL.md").exists()

    # Directory named SKILL.md is safely skipped instead of crashing with IsADirectoryError.
    (paths.claude_home / "skills" / "rehitch" / "SKILL.md").mkdir(parents=True, exist_ok=True)
    dir_actions = {h: s for h, _, s in installer.install_all(dry_run=False)}
    assert dir_actions["claude"] == "skipped_unmanaged"
