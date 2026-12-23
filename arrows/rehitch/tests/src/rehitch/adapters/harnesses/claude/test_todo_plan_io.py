import os
from pathlib import Path

import pytest

from rehitch.adapters.harnesses.claude.todo_plan_io import read_claude_todos_and_plans

SESSION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _home_with_plan(root: Path) -> tuple[Path, Path]:
    plan = root / "claude" / "plans" / "auth.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("# Auth plan", encoding="utf-8")
    return root / "claude", plan


def _plans_read(claude_home: Path, reference: str) -> list[str]:
    records = [{"toolUseResult": {"filePath": reference}}]
    return [art.title for art in read_claude_todos_and_plans(claude_home, SESSION_ID, records)]


@pytest.mark.skipif(os.name != "nt", reason="only Windows opens another host for a doubled leading slash")
def test_network_plan_path_outside_the_plans_folder_is_never_opened(tmp_path: Path) -> None:
    claude_home, plan = _home_with_plan(tmp_path)
    # A device path to the local plan stands in for a share, so no host is involved. It resolves to
    # the plan itself, so finding the plan here would show that the path had been opened.
    assert _plans_read(claude_home, "\\\\.\\" + str(plan)) == []


@pytest.mark.skipif(os.name != "nt", reason="only Windows opens another host for a doubled leading slash")
def test_plan_is_still_read_when_the_users_own_home_is_a_network_path(tmp_path: Path) -> None:
    claude_home, plan = _home_with_plan(tmp_path)
    assert _plans_read(Path("\\\\?\\" + str(claude_home)), "\\\\?\\" + str(plan)) == ["auth.md"]


@pytest.mark.skipif(os.name != "nt", reason="only Windows opens another host for a doubled leading slash")
def test_network_plan_path_that_climbs_is_not_taken_for_one_inside_the_plans_folder(tmp_path: Path) -> None:
    claude_home, _ = _home_with_plan(tmp_path)
    network_home = Path("\\\\.\\" + str(claude_home))
    assert _plans_read(network_home, str(network_home / "plans" / "auth.md")) == ["auth.md"]
    assert _plans_read(network_home, str(network_home / "plans" / ".." / "plans" / "auth.md")) == []


def test_plan_reached_through_a_symlinked_home_is_still_read(tmp_path: Path) -> None:
    claude_home, plan = _home_with_plan(tmp_path)
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(claude_home, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks unavailable on this platform")
    assert _plans_read(alias, str(plan)) == ["auth.md"]
    assert _plans_read(claude_home, str(alias / "plans" / "auth.md")) == ["auth.md"]


def test_slug_or_session_id_that_reads_as_a_drive_finds_nothing_and_does_not_crash(tmp_path: Path) -> None:
    claude_home, _ = _home_with_plan(tmp_path)
    (claude_home / "todos").mkdir()
    assert read_claude_todos_and_plans(claude_home, "D:session", []) == []
    assert read_claude_todos_and_plans(claude_home, SESSION_ID, [{"slug": "D:auth"}]) == []
