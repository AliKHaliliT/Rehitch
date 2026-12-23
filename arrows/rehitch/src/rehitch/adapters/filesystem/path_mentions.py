import ntpath
import os
import posixpath
import re
from pathlib import Path

from rehitch.adapters.filesystem.os_paths import file_uri_to_path, normalize_cwd_path

_DRIVE_RE = re.compile(r"[A-Za-z]:[\\/]")
# An absolute path in running text, which is a file URI, a drive, a share, a home path, or two folders after a slash.
_PATH_RE = re.compile(
    r"""(?<![\w.~\\/-])(?:file://|[A-Za-z]:[\\/]|\\\\(?=\w)|~[\\/]|/(?=[^\s"'`<>|,;()\[\]\\/]+/))[^\s"'`<>|,;()\[\]]+"""
)
# Folders of the system, and those in which programs keep their own data, say nothing about a project.
_NO_PROJECT_RE = re.compile(
    r"/(?:bin|dev|etc|lib(?:32|64)?|proc|sbin|sys|tmp|usr)(?:/|$)"
    r"|[a-z]:/(?:windows|programdata|program(?: files[^/]*)?)(?:/|$)"
    r"|(?:~|/root|(?:[a-z]:)?/(?:home|users)/[^/]+)/(?:\.|(?:appdata|library)(?:/|$))",
    re.IGNORECASE,
)


def is_absolute_anywhere(path: str) -> bool:

    """

    Decide from the text alone whether `path` is absolute on any of the supported systems.


    Parameters
    ----------
    path : str
        One path, in either slash style.


    Returns
    -------
    is_absolute : bool
        `True` for a POSIX or Windows absolute path and for a path from the home folder.


    Raises
    ------
    None.

    """

    return posixpath.isabs(path) or ntpath.isabs(path) or path.startswith(("~/", "~\\"))


def names_project_place(path: str) -> bool:

    """

    Decide from the text alone whether `path` is absolute and could lead to somebody's project.


    Parameters
    ----------
    path : str
        One path, in either slash style.


    Returns
    -------
    is_place : bool
        `False` for a relative path, a system folder, and a folder where programs keep their own data.


    Raises
    ------
    None.

    """

    return is_absolute_anywhere(path) and _NO_PROJECT_RE.match(path.replace("\\", "/")) is None


def _workspace_spellings(cwd: str) -> list[str]:
    spellings = [cwd, normalize_cwd_path(cwd)]
    home = str(Path.home())
    spellings += [f"~{name[len(home) :]}" for name in spellings if name.lower().startswith(home.lower() + os.sep)]
    return [name for name in dict.fromkeys(spellings) if name.strip("\\/")]


def _workspace_pattern(name: str) -> re.Pattern[str]:
    folders = [re.escape(part) for part in re.split(r"[\\/]+", name) if part]
    start = r"(?<![\w.~\\/-])[\\/]+" if name[0] in "\\/" else r"(?<![\w.~-])"
    ignore_case = os.name == "nt" or _DRIVE_RE.match(name) is not None
    return re.compile(start + r"[\\/]+".join(folders) + r"(?![\w-]|\.\w)", re.IGNORECASE if ignore_case else 0)


def _is_above(path: str, name: str) -> bool:
    above, below = ([part.lower() for part in re.split(r"[\\/]+", item) if part] for item in (path, name))
    return below[: len(above)] == above


def path_verdict(text: str, cwd: str) -> bool | None:

    """

    Decide by the paths a note mentions whether it belongs to the workspace `cwd`.


    Parameters
    ----------
    text : str
        Note in free text.
    cwd : str
        Workspace path the note is judged for.


    Returns
    -------
    belongs : bool | None
        `True` when the note names the workspace or a path inside it, `False` when it names other places
        alone, and `None` when it names no place that could be a project.


    Raises
    ------
    None.


    Notes
    -----
    A folder above the workspace decides nothing, because it holds the workspace and others.

    """

    spellings = _workspace_spellings(cwd)
    mentioned = [file_uri_to_path(found.rstrip(".:!?")) for found in _PATH_RE.findall(text)]
    if any(_workspace_pattern(name).search(part) for name in spellings for part in (text, *mentioned)):
        return True
    elsewhere = [
        path for path in mentioned if names_project_place(path) and not any(_is_above(path, name) for name in spellings)
    ]
    return False if elsewhere else None
