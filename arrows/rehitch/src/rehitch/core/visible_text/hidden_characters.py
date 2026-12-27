import re

# A tab and a line feed are layout. The others hide text, reorder a line, or steer a terminal.
_HIDDEN_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def show_hidden_characters(text: str) -> str:

    """

    Write every character that a reader cannot see and a program acts on as a visible escape such as `\\x1b`.


    Parameters
    ----------
    text : str
        Text Rehitch did not write.


    Returns
    -------
    shown : str
        The same text with its tabs and line feeds, and without any other control or reordering character.


    Raises
    ------
    None.

    """

    return _HIDDEN_RE.sub(lambda found: found[0].encode("unicode_escape").decode("ascii"), text)
