from datetime import UTC, datetime


def epoch_ms_to_iso(value: object) -> str | None:

    """

    Turn a time from an OpenCode record into RFC 3339 text.


    Parameters
    ----------
    value : object
        Milliseconds or seconds since 1970, or text that is a timestamp already.


    Returns
    -------
    timestamp : str | None
        Timestamp in UTC, or `None` for a missing value and for a number no calendar date has.


    Raises
    ------
    None.

    """

    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        try:
            moment = datetime.fromtimestamp(value / 1000 if value > 10_000_000_000 else value, tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
        return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None
