import json

# Pydantic stops at about 255 levels when it writes a model, and recursive code of our own at the limit of Python.
MAX_JSON_DEPTH = 200


def _is_too_deep(loaded: object) -> bool:
    level = [loaded]
    for _ in range(MAX_JSON_DEPTH):
        level = [
            child
            for item in level
            for child in (item.values() if isinstance(item, dict) else item if isinstance(item, list) else ())
            if isinstance(child, (dict, list))
        ]
        if not level:
            return False
    return True


def load_json(text: str) -> object:

    """

    Parse JSON from a session or a bundle, with one error for every text that cannot be used.


    Parameters
    ----------
    text : str
        JSON document that Rehitch did not write.


    Returns
    -------
    loaded : object
        Parsed value.


    Raises
    ------
    JSONDecodeError
        When the text is no JSON, nests deeper than `MAX_JSON_DEPTH`, or holds an integer with more digits
        than Python converts.


    Notes
    -----
    `json.loads` raises `RecursionError` and a plain `ValueError` for the last two, which most callers
    never expected, so one such session stopped the listing of all others.

    """

    try:
        loaded: object = json.loads(text)
    except json.JSONDecodeError:
        raise
    except RecursionError:
        raise json.JSONDecodeError("Nested too deeply", text, 0) from None
    except ValueError as exc:
        raise json.JSONDecodeError(str(exc), text, 0) from None
    if text.count("[") + text.count("{") > MAX_JSON_DEPTH and _is_too_deep(loaded):
        raise json.JSONDecodeError("Nested too deeply", text, 0)
    return loaded
