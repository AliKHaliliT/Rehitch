import re
import sys

_UNSAFE_NAME_CHAR_RE = re.compile("[/\\\\:\x00\ud800-\udfff]")


_WINDOWS_REFUSED_RE = re.compile(r'[<>"|?*\x01-\x1f]|[. ]$')
_WINDOWS_DEVICE_RE = re.compile(r"(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.IGNORECASE)


def is_safe_file_name(name: str) -> bool:

    """

    Decide whether `name` is one plain file name on every OS, so joining it never leaves its folder.


    Parameters
    ----------
    name : str
        Candidate file name, one path segment as a bundle, a transcript, or a local folder gives it.


    Returns
    -------
    is_safe : bool
        `False` for an empty name, `.`, `..`, or a name holding a separator, a colon, a null byte,
        or a character that UTF-8 cannot store.


    Raises
    ------
    None.


    Notes
    -----
    A colon is refused because Windows reads `D:name` as a path on drive D and `name:stream` as a
    second stream of `name`.

    """

    return name not in {"", ".", ".."} and _UNSAFE_NAME_CHAR_RE.search(name) is None


def is_safe_relpath(path: str) -> bool:

    """

    Decide whether every segment of the `/`-separated `path` is a safe file name.


    Parameters
    ----------
    path : str
        Relative path as a bundle records it.


    Returns
    -------
    is_safe : bool
        `True` when joining `path` to a folder stays inside that folder on every OS.


    Raises
    ------
    None.

    """

    return all(is_safe_file_name(segment) for segment in path.split("/"))


def storable_relpath(path: str, taken: set[str], platform: str = sys.platform) -> str:

    """

    Give a file of a bundle a name this system can store, next to the ones already placed.


    Parameters
    ----------
    path : str
        Safe relative path as the bundle records it.
    taken : set[str]
        Names already given out in the same folder tree; the new one is added.
    platform : str
        Platform identifier in the form of `sys.platform`.


    Returns
    -------
    storable : str
        `path` itself where that works, otherwise a name close to it.


    Raises
    ------
    None.


    Notes
    -----
    Windows refuses some characters and device names, and neither Windows nor macOS tells two names apart
    that differ in letter case alone.

    """

    folds_case = platform in {"win32", "darwin"}
    segments = path.split("/")
    if platform == "win32":
        segments = [_WINDOWS_REFUSED_RE.sub("_", segment) for segment in segments]
        segments = [f"_{segment}" if _WINDOWS_DEVICE_RE.match(segment) else segment for segment in segments]
    folder, name = segments[:-1], segments[-1]
    stem, dot, suffix = name.partition(".") if not name.startswith(".") else (name, "", "")
    candidate, number = "/".join(segments), 1
    while (candidate.casefold() if folds_case else candidate) in taken:
        number += 1
        candidate = "/".join([*folder, f"{stem}~{number}{dot}{suffix}"])
    taken.add(candidate.casefold() if folds_case else candidate)
    return candidate
