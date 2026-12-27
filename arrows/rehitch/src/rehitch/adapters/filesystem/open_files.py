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
    _QUERY_LIMITED_INFORMATION = 0x1000
    _COMMAND_LINE = 60

    class _Text(ctypes.Structure):
        _fields_ = (("length", ctypes.c_ushort), ("room", ctypes.c_ushort), ("start", ctypes.c_void_p))

    def _read_windows_commands() -> str:
        kernel, system = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll")
        kernel.OpenProcess.restype = ctypes.c_void_p
        pids, used = (ctypes.c_ulong * 65_536)(), ctypes.c_ulong()
        kernel.K32EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(used))
        found: list[str] = []
        for pid in pids[: used.value // ctypes.sizeof(ctypes.c_ulong)]:
            process = ctypes.c_void_p(kernel.OpenProcess(_QUERY_LIMITED_INFORMATION, False, pid))
            if not process:
                continue
            size = ctypes.c_ulong()
            system.NtQueryInformationProcess(process, _COMMAND_LINE, None, 0, ctypes.byref(size))
            answer = ctypes.create_string_buffer(max(size.value, ctypes.sizeof(_Text)))
            if system.NtQueryInformationProcess(process, _COMMAND_LINE, answer, len(answer), ctypes.byref(size)) == 0:
                text = _Text.from_buffer(answer)
                found.append(ctypes.wstring_at(text.start, text.length // 2) if text.start else "")
            kernel.CloseHandle(process)
        return "\n".join(found)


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
        return _read_windows_commands()
    program = find_program("ps")
    if program is None:
        return ""
    try:
        listed = subprocess.run([program, "-axww", "-o", "command="], capture_output=True, check=False, timeout=30)  # noqa: S603  # fixed program without a shell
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
