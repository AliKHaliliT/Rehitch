import subprocess
import sys
from pathlib import Path

from rehitch.adapters.filesystem import is_file_open, is_named_by_program


def test_file_counts_as_open_while_a_program_holds_it(tmp_path: Path) -> None:
    path = tmp_path / "a.db"
    assert not is_file_open(path)
    path.write_bytes(b"a")
    with path.open("rb"):
        assert is_file_open(path)
    assert not is_file_open(path)


def test_session_counts_as_named_while_a_program_runs_that_was_started_with_its_id() -> None:
    session_id = "5b1f7a52-0c1d-4a55-9d0e-2f6f4a1c7e90"
    command = [sys.executable, "-c", "import sys; sys.stdin.read()", session_id.upper()]
    with subprocess.Popen(command, stdin=subprocess.PIPE) as program:  # noqa: S603  # this interpreter, without a shell
        assert is_named_by_program(session_id)
        program.communicate()
    assert not is_named_by_program(session_id)
