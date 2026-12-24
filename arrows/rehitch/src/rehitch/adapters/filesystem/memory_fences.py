import re
from collections.abc import Callable

# A begin marker without its end takes along the text where no later one could have it, so nothing is searched twice.
_FENCE_RE = re.compile(
    r"<!--\s*rehitch:begin(?:(?P<attrs>[^>]*)-->.*?<!--\s*rehitch:end\s*-->\s*|[^>]*-->.*|[^>]*)",
    re.DOTALL,
)


def drop_memory_fences(text: str, is_dropped: Callable[[str], bool] = lambda attrs: True) -> str:

    """

    Remove the sections that Rehitch manages from a memory file and keep the user's own notes.


    Parameters
    ----------
    text : str
        Content of a memory file, which may hold any number of fenced sections.
    is_dropped : Callable[[str], bool]
        Decides by the attributes of a begin marker whether its section goes; by default every one does.


    Returns
    -------
    notes : str
        `text` without the dropped sections, where a begin marker that no end marker follows stays as it is.


    Raises
    ------
    None.

    """

    def _replace(fence: re.Match[str]) -> str:
        attrs = fence["attrs"]
        return "" if attrs is not None and is_dropped(attrs) else fence[0]

    return _FENCE_RE.sub(_replace, text)
