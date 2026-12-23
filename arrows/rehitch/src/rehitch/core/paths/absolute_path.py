import ntpath
import os
import posixpath


def is_absolute_path(path: str, os_name: str | None = None) -> bool:

    """

    Decide from the text alone whether `path` names the same place wherever Rehitch is started.


    Parameters
    ----------
    path : str
        Path exactly as written.
    os_name : str | None
        Optional OS family override (`nt` or any other name); defaults to `os.name`.


    Returns
    -------
    is_absolute : bool
        `False` for a relative path, `~`, and on Windows a path without a drive or without a folder.


    Raises
    ------
    None.

    """

    effective_os = os.name if os_name is None else os_name
    return ntpath.isabs(path) if effective_os == "nt" else posixpath.isabs(path)
