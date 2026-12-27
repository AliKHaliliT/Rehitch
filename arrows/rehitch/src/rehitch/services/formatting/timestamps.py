from datetime import UTC, datetime


def read_timestamp(raw: str | None) -> datetime | None:

    """

    Read a timestamp of a session as a moment in UTC.


    Parameters
    ----------
    raw : str | None
        Timestamp as a harness stored it. One without a time zone counts as UTC.


    Returns
    -------
    moment : datetime | None
        The moment, or `None` when there is none or it cannot be read.


    Raises
    ------
    None.

    """

    try:
        moment = datetime.fromisoformat(raw or "")
        return (moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment).astimezone(UTC)
    except (ValueError, OverflowError):
        return None
