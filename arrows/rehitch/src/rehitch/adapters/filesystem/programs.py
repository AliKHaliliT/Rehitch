import os
import shutil


def find_program(name: str, search_path: str | None = None) -> str | None:

    """

    Locate an installed program in the folders of `PATH`, never in the current folder.


    Parameters
    ----------
    name : str
        Program name without a folder.
    search_path : str | None
        Folders to search, joined as in `PATH`; defaults to `PATH` itself.


    Returns
    -------
    program_path : str | None
        Full path of the first match, or `None` when no absolute folder on the path holds the program.


    Raises
    ------
    None.


    Notes
    -----
    On Windows `shutil.which` looks in the current folder first, so a `claude.bat` in a cloned repository
    would run in place of the installed harness.

    """

    for folder in (os.environ.get("PATH", os.defpath) if search_path is None else search_path).split(os.pathsep):
        if os.path.isabs(folder) and (found := shutil.which(os.path.join(folder, name))):
            return found
    return None


def program_env(**extra: str) -> dict[str, str]:

    """

    Build the environment for a harness command that Rehitch starts on its own account.


    Parameters
    ----------
    **extra : str
        Variables set on top of the current environment.


    Returns
    -------
    env : dict[str, str]
        Copy of the current environment in which `cmd.exe` finds no program in the current folder.


    Raises
    ------
    None.


    Notes
    -----
    A harness installed through npm is a `.cmd` script on Windows that starts `node` by its name alone.

    """

    return {**os.environ, "NoDefaultCurrentDirectoryInExePath": "1", **extra}
