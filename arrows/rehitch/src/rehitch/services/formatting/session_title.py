from rehitch.domain.schemas.events import UserMessageEvent
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import CanonicalSession

_LONGEST_TITLE = 80


def choose_title(session: CanonicalSession, source_harness: HarnessId) -> str:

    """

    Name a session for a harness that lists sessions by title.


    Parameters
    ----------
    session : CanonicalSession
        Session to name.
    source_harness : HarnessId
        Harness the session comes from, for a session without words.


    Returns
    -------
    title : str
        The session's own title, or the first line the user wrote. A line in brackets is a note, not the user's.


    Raises
    ------
    None.

    """

    if session.title:
        return session.title
    lines = (line.strip() for ev in session.events if isinstance(ev, UserMessageEvent) for line in ev.text.splitlines())
    first = next((line for line in lines if line and not line.startswith("[")), None)
    if first is None:
        return f"Rehitch from {source_harness}"
    return first if len(first) <= _LONGEST_TITLE else f"{first[: _LONGEST_TITLE - 3]}..."
