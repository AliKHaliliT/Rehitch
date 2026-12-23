import os
import re

_WINDOWS_NETWORK_RE = re.compile(r"[\\/](?:[\\/]|\?\?[\\/])")


def names_network_path(path: str, os_name: str | None = None) -> bool:

    """

    Decide from the text alone whether Windows would leave the local disk to open `path`.

    Windows connects to the host of a share as soon as the path is opened, even to ask whether it
    exists, and offers that host the user's credentials, so a path from someone else is judged here
    before any filesystem call sees it.


    Parameters
    ----------
    path : str
        Path exactly as written, in either slash style.
    os_name : str | None
        Optional OS family override (`nt` or any other name); defaults to `os.name`.


    Returns
    -------
    is_network : bool
        `True` on Windows for a share or a device path, `False` for every path on another OS.


    Raises
    ------
    None.


    Notes
    -----
    A device path, two separators and `?` or `.`, or one separator and `??`, counts even when it
    names a local drive, because the same prefix also reaches a share. Elsewhere a doubled leading
    slash is an ordinary local path.

    """

    effective_os = os.name if os_name is None else os_name
    return effective_os == "nt" and _WINDOWS_NETWORK_RE.match(path) is not None
