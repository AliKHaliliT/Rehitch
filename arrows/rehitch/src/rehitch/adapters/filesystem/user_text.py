from pathlib import Path

from rehitch.domain.exceptions import TargetConflictError


def read_text_to_extend(path: Path) -> str:

    """

    Read a text file of the user's that is about to be written back with something added.


    Parameters
    ----------
    path : Path
        File that may hold notes Rehitch did not write.


    Returns
    -------
    text : str
        Text with Unix line endings, or an empty string when the file does not exist.


    Raises
    ------
    TargetConflictError
        When the file is not UTF-8, because writing it back would damage the notes in it.

    """

    if not path.exists():
        return ""
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = None
    # UTF-16 without a byte-order mark is valid UTF-8 full of null characters.
    if text is None or "\x00" in text:
        raise TargetConflictError(
            f"{path} is not UTF-8 text, so adding memories would damage the notes in it. "
            "Save it as UTF-8, or leave out --sync-memories."
        )
    return text
