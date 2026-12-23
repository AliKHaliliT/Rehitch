import ast
import json
import os
import subprocess
import sys
from contextlib import chdir
from pathlib import Path

from rehitch.adapters.filesystem import find_program

PACKAGE_ROOT = Path(__file__).resolve().parents[5] / "src" / "rehitch"


def _install(folder: Path, name: str, *lines: str) -> Path:
    folder.mkdir(exist_ok=True)
    program = folder / (f"{name}.bat" if os.name == "nt" else name)
    program.write_text("\n".join(("@echo off" if os.name == "nt" else "#!/bin/sh", *lines, "")), encoding="ascii")
    program.chmod(0o755)
    return program


def test_a_program_in_the_current_folder_is_never_found(tmp_path: Path) -> None:
    planted = _install(tmp_path / "repo", "agy", "echo planted")
    installed = _install(tmp_path / "bin", "agy", "echo installed")
    here = ("", ".")
    with chdir(planted.parent):
        found = find_program("agy", os.pathsep.join((*here, str(installed.parent))))
        assert found is not None
        assert Path(found) == installed
        assert find_program("agy", os.pathsep.join(here)) is None


def test_no_command_runs_a_program_that_a_repository_brings(tmp_path: Path) -> None:
    home, repo, marker = tmp_path / "home", tmp_path / "repo", tmp_path / "planted-ran"
    home.mkdir()
    for name in ("agy", "claude", "codex", "opencode", "git", "node"):
        _install(repo, name, f'echo {name} >> "{marker}"', "echo 6.6.6")
    # A harness installed through npm is a script that starts node by its name alone.
    installed = _install(tmp_path / "bin", "claude", "node" if os.name == "nt" else "exec node")
    _install(installed.parent, "node", "echo 2.1.0")
    system = [r"C:\Windows\System32"] if os.name == "nt" else ["/usr/bin", "/bin"]
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "COMSPEC", "PATHEXT") if key in os.environ}
    env |= dict.fromkeys(("HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA"), str(home))
    env["PATH"] = os.pathsep.join((str(installed.parent), *system))

    listed = subprocess.run(
        [sys.executable, "-m", "rehitch", "providers", "--json"], cwd=repo, env=env, capture_output=True, check=True
    )
    assert not marker.exists()
    claude = next(row for row in json.loads(listed.stdout) if row["harness"] == "claude")
    assert claude["detail"] == "2.1.0"


def test_every_module_looks_programs_up_through_find_program() -> None:
    callers = {
        path.name
        for path in PACKAGE_ROOT.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        if isinstance(node, ast.Attribute) and node.attr == "which"
    }
    assert callers == {"programs.py"}
