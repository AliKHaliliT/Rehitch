import ast
import logging
import subprocess
import sys
from pathlib import Path

from rehitch import __version__
from rehitch.__main__ import main

PACKAGE_ROOT = Path(__file__).resolve().parents[3] / "src" / "rehitch"
UNIX_ONLY_MODULES = frozenset(
    {"fcntl", "termios", "tty", "curses", "pwd", "grp", "resource", "posix"}
)


def test_package_attaches_null_handler() -> None:
    package_logger = logging.getLogger("rehitch")
    assert any(isinstance(handler, logging.NullHandler) for handler in package_logger.handlers)


def test_import_performs_no_env_read_and_exposes_version() -> None:
    import os

    assert isinstance(__version__, str) and __version__
    minimal_env: dict[str, str] = {"PATH": ""}
    if os.name == "nt":
        for key in ("SYSTEMROOT", "COMSPEC"):
            if key in os.environ:
                minimal_env[key] = os.environ[key]
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import os, rehitch; "
                "bad = {k for k in os.environ if k.startswith(('REHITCH', 'CLAUDE', 'CODEX', 'ANTIGRAVITY', 'OPENCODE'))}; "
                "assert not bad; assert rehitch.__version__"
            ),
        ],
        env=minimal_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr


def test_no_module_imports_a_unix_only_stdlib_module() -> None:
    offenders: list[tuple[str, str]] = []
    for py_file in sorted(PACKAGE_ROOT.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".", 1)[0]
                    if top in UNIX_ONLY_MODULES:
                        offenders.append((str(py_file), top))
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                top = node.module.split(".", 1)[0]
                if top in UNIX_ONLY_MODULES:
                    offenders.append((str(py_file), top))
    assert not offenders, f"Unix-only stdlib imports forbidden: {offenders}"


def test_changelog_opens_with_the_version_the_package_names() -> None:
    changelog = (PACKAGE_ROOT.parents[1] / "CHANGELOG.md").read_text(encoding="utf-8")
    assert next(line for line in changelog.splitlines() if line.startswith("## ")) == f"## {__version__}"


def test_main_entrypoint_returns_zero() -> None:
    assert main(["--version"]) == 0
