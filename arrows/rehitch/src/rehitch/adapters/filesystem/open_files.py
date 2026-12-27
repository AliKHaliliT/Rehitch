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
