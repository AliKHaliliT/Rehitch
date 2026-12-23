import re

_UNSAFE_NAME_CHAR_RE = re.compile("[/\\\\:\x00\ud800-\udfff]")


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
