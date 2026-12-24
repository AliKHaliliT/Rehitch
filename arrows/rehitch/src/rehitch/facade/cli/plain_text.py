import re

# Blanks are looked at from the start of their run alone, since a search from each one takes far too long.
_LINE_BREAK_RE = re.compile(r"(?<!\s)\s*[\t-\r\x1c-\x1f\x85\u2028\u2029]\s*")
_HIDING_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
_HIDING_IN_JSON_RE = re.compile(r"[\x7f-\x9f\u2028-\u202e\u2066-\u2069]")


def plain_line(text: str) -> str:

    """

    Put text from a session, a bundle, or a path on one line that shows all of it.


    Parameters
    ----------
    text : str
        Text Rehitch did not write.


    Returns
    -------
    line : str
        The text with every line break and tab as one space, and every control character and every
        character that reorders a line as a visible escape such as `\\x1b`.


    Raises
    ------
    None.


    Notes
    -----
    A terminal acts on such characters. They can add a line that looks like Rehitch's own, hide the rest
    of a line, or write to the clipboard. The plain direction marks of right-to-left scripts stay, because
    they are ordinary text there and reorder nothing.

    """

    one_line = _LINE_BREAK_RE.sub(" ", text)
    return _HIDING_RE.sub(lambda found: found[0].encode("unicode_escape").decode("ascii"), one_line)


def plain_json(text: str) -> str:

    """

    Escape the control and reordering characters that `json.dumps` leaves as they are.


    Parameters
    ----------
    text : str
        Serialized JSON document.


    Returns
    -------
    text : str
        JSON with the same values that is safe to show in a terminal.


    Raises
    ------
    None.

    """

    return _HIDING_IN_JSON_RE.sub(lambda found: f"\\u{ord(found[0]):04x}", text)
