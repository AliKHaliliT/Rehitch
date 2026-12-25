import os
from pathlib import Path

import pytest

from rehitch.adapters.harnesses.opencode.cli_bridge import SubprocessOpenCodeBridge
from rehitch.domain.exceptions import CorruptSessionError


def _install_opencode(folder: Path, reply: str) -> Path:
    # A stand-in that notes its arguments and answers as OpenCode 2.6.7 does, always with exit code zero.
    log = folder / "arguments.txt"
    windows = os.name == "nt"
    program = folder / ("opencode.bat" if windows else "opencode")
    note = f'echo %* > "{log}"' if windows else f'echo "$@" > "{log}"'
    program.write_text("\n".join(("@echo off" if windows else "#!/bin/sh", note, f"echo {reply}", "")), encoding="ascii")
    program.chmod(0o755)
    return log


def test_import_names_the_workspace_because_opencode_ignores_the_one_in_the_file(tmp_path: Path) -> None:
    log = _install_opencode(tmp_path, "Imported session: ses_1")
    SubprocessOpenCodeBridge(str(tmp_path)).import_bundle(tmp_path / "one.json", str(tmp_path / "workspace"))
    arguments = log.read_text(encoding="utf-8").split()
    assert arguments[:4] == ["session", "import", "--standalone", "--directory"]
    assert [Path(value).name for value in arguments[4:]] == ["workspace", "one.json"]


def test_import_that_opencode_refuses_with_exit_code_zero_is_an_error(tmp_path: Path) -> None:
    _install_opencode(tmp_path, "Session already exists")
    with pytest.raises(CorruptSessionError, match="import failed"):
        SubprocessOpenCodeBridge(str(tmp_path)).import_bundle(tmp_path / "one.json", str(tmp_path))
