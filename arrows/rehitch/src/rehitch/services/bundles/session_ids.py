import re
import uuid
from collections.abc import Callable, Mapping
from typing import NamedTuple

from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.provenance import HarnessId

_OPENCODE_ID_RE = re.compile(r"ses_[A-Za-z0-9_-]+")


def _is_canonical_uuid(value: str) -> bool:
    try:
        return str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def _is_uuid4(value: str) -> bool:
    return _is_canonical_uuid(value) and uuid.UUID(value).version == 4


def _is_opencode_id(value: str) -> bool:
    return _OPENCODE_ID_RE.fullmatch(value) is not None


def _fresh_uuid() -> str:
    return str(uuid.uuid4())


def _fresh_opencode_id() -> str:
    return f"ses_{uuid.uuid4().hex[:24]}"


class _IdForm(NamedTuple):
    described: str
    matches: Callable[[str], bool]
    fresh: Callable[[], str]


_ID_FORMS: dict[HarnessId, _IdForm] = {
    "claude": _IdForm("a version 4 UUID", _is_uuid4, _fresh_uuid),
    "codex": _IdForm("a UUID", _is_canonical_uuid, _fresh_uuid),
    "antigravity": _IdForm("a UUID", _is_canonical_uuid, _fresh_uuid),
    "opencode": _IdForm(
        "`ses_` followed by letters, digits, `_` or `-`", _is_opencode_id, _fresh_opencode_id
    ),
}


def choose_target_session_id(
    harness: HarnessId,
    source_session_id: str,
    *,
    preserve: bool,
) -> str:

    """

    Choose the ID an imported session is stored under, keeping the bundle's own only when asked.

    The ID becomes a file name and a word of the resume command, and whoever wrote the bundle chose
    it, so a preserved one must have the exact form `harness` gives its own sessions.


    Parameters
    ----------
    harness : HarnessId
        Harness whose store receives the session.
    source_session_id : str
        Session ID recorded in the bundle.
    preserve : bool
        Keep `source_session_id` when `True`; mint a fresh ID in the harness's form when `False`.


    Returns
    -------
    target_session_id : str
        ID that is safe to use in store paths and in the resume command.


    Raises
    ------
    CorruptSessionError
        When `preserve` is set and `source_session_id` is not in the harness's own form.

    """

    form = _ID_FORMS[harness]
    if not preserve:
        return form.fresh()
    if not form.matches(source_session_id):
        raise CorruptSessionError(
            f"Bundle session ID {source_session_id!r} is not {form.described}, the form {harness} "
            "gives its own IDs, so it cannot be preserved. Drop --preserve-id to import the session "
            "under a fresh ID."
        )
    return source_session_id


def rename_session_ids(text: str, renamed: Mapping[str, str]) -> str:

    """

    Replace every old session ID in `text` by the new one.


    Parameters
    ----------
    text : str
        Text that can name a session.
    renamed : Mapping[str, str]
        New ID by old ID.


    Returns
    -------
    text : str
        The same text with each mention of an old ID replaced once.


    Raises
    ------
    None.

    """

    if not renamed:
        return text
    return re.sub("|".join(map(re.escape, renamed)), lambda match: renamed[match.group()], text)
