import os
import subprocess
import sys
from pathlib import Path

from rehitch.adapters.filesystem.programs import find_program

if sys.platform == "win32":
    import ctypes

    _GENERIC_READ = 0x80000000
    _OPEN_EXISTING = 3
    _SHARING_VIOLATION = 32


def is_file_open(path: Path) -> bool:

    """

    Tell whether a program of this user has a file open.

    A program that opens the file only for the moment it writes goes unseen.


    Parameters
    ----------
    path : Path
        File to ask about.


    Returns
    -------
    is_open : bool
        `True` when some program holds the file, and `False` when none does or nobody can tell.


    Raises
    ------
    None.

    """

    if not path.is_file():
        return False
    if sys.platform == "win32":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateFileW.restype = ctypes.c_void_p
        # Asking to share the file with nobody fails while anybody has it.
        handle = kernel.CreateFileW(str(path), _GENERIC_READ, 0, None, _OPEN_EXISTING, 0, None)
        if handle != ctypes.c_void_p(-1).value:
            kernel.CloseHandle(ctypes.c_void_p(handle))
            return False
        return ctypes.get_last_error() == _SHARING_VIOLATION
    if sys.platform == "linux":
        return _linux_holds(str(path.resolve()))
    lsof = find_program("lsof")
    if lsof is None:
        return False
    try:
        found = subprocess.run([lsof, "-t", "--", str(path)], capture_output=True, check=False, timeout=15)  # noqa: S603  # fixed program without a shell
    except (OSError, subprocess.TimeoutExpired):
        return False
    return bool(found.stdout.strip())


def _linux_holds(target: str) -> bool:
    for process in Path("/proc").glob("[0-9]*"):
        try:
            handles = list((process / "fd").iterdir())
        except OSError:
            continue
        for handle in handles:
            try:
                if os.readlink(handle) == target:
                    return True
            except OSError:
                continue
    return False


def _read_commands() -> str:
    if sys.platform == "linux":
        found = []
        for process in Path("/proc").glob("[0-9]*"):
            try:
                found.append((process / "cmdline").read_bytes().decode("utf-8", "replace"))
            except OSError:
                continue
        return "\n".join(found)
    if sys.platform == "win32":
        program = find_program("powershell") or find_program("pwsh")
        ask = "Get-CimInstance Win32_Process -Property CommandLine | ForEach-Object CommandLine"
        words = ["-NoProfile", "-NonInteractive", "-Command", ask]
    else:
        program, words = find_program("ps"), ["-axww", "-o", "command="]
    if program is None:
        return ""
    try:
        listed = subprocess.run([program, *words], capture_output=True, check=False, timeout=30)  # noqa: S603  # fixed program without a shell
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return listed.stdout.decode("utf-8", "replace")


def is_named_by_program(session_id: str) -> bool:

    """

    Tell whether a running program was started with a session's ID, as every resume command does.

    A session that was picked from a list inside its harness goes unseen.


    Parameters
    ----------
    session_id : str
        ID to look for in the command lines of all programs.


    Returns
    -------
    is_named : bool
        `False` when no command line holds the ID, or when nobody can tell.


    Raises
    ------
    None.

    """

    return session_id.lower() in _read_commands().lower()
