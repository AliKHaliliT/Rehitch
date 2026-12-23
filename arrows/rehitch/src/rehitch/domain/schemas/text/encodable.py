import re
from typing import Annotated

from pydantic import AfterValidator, PlainSerializer

_SURROGATE_ESCAPE_RE = re.compile(r"\\u[dD][89a-fA-F]")
# Every escape is matched whole, so a backslash that is itself escaped never starts the next one.
_JSON_ESCAPE_RE = re.compile(
    r"\\(?:u[dD][89abAB][0-9a-fA-F]{2}\\u[dD][c-fC-F][0-9a-fA-F]{2}"
    r"|(?P<lone>u[dD][89a-fA-F][0-9a-fA-F]{2})"
    r"|.)",
    re.DOTALL,
)


def replace_lone_surrogates(text: str) -> str:

    """

    Replace each lone surrogate in `text` with U+FFFD, so that the result encodes as UTF-8.


    Parameters
    ----------
    text : str
        Any string, which in Python may hold half of a UTF-16 pair without the other half.


    Returns
    -------
    encodable : str
        `text` itself when it encodes already; otherwise a copy where two halves that meet become
        their character and every other half becomes U+FFFD.


    Raises
    ------
    None.

    """

    if text.isascii():
        return text
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    return text


def replace_lone_surrogate_escapes(json_text: str) -> str:

    """

    Replace each lone surrogate in JSON text, written out or as an escape, with U+FFFD.

    An escape such as `\\ud83d` is plain ASCII until somebody parses the JSON, so it passes every
    check on the text itself and fails in whichever writer parses it.


    Parameters
    ----------
    json_text : str
        JSON document held as a string.


    Returns
    -------
    encodable : str
        `json_text` with nothing but its lone surrogates changed, so parsing it yields text that
        encodes as UTF-8.


    Raises
    ------
    None.

    """

    encodable = replace_lone_surrogates(json_text)
    if _SURROGATE_ESCAPE_RE.search(encodable) is None:
        return encodable
    return _JSON_ESCAPE_RE.sub(lambda escape: r"\ufffd" if escape["lone"] else escape[0], encodable)


# Text from a session, which a harness may have cut in the middle of a character.
EncodableText = Annotated[str, AfterValidator(replace_lone_surrogates)]
# The same for a field that holds JSON a writer will parse.
EncodableJson = Annotated[str, AfterValidator(replace_lone_surrogate_escapes)]
# A path, exact in memory because an undecodable file name must still open its file, and encodable
# once it is serialized as JSON.
NativePath = Annotated[str, PlainSerializer(replace_lone_surrogates, when_used="json")]
