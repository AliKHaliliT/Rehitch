import base64
import binascii
from collections.abc import Collection
from typing import NamedTuple

from rehitch.core.config import FileKind
from rehitch.domain.schemas.events import MediaAttachment, TimelineEvent, ToolExchangeEvent, UserMessageEvent
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import CanonicalSession

_MODEL_IMAGES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
_TEXT_TYPES = frozenset(
    {
        "application/json",
        "application/x-ndjson",
        "application/xml",
        "application/yaml",
        "application/x-yaml",
        "application/toml",
        "application/javascript",
        "application/typescript",
        "application/x-sh",
        "application/sql",
        "image/svg+xml",
    }
)
_DOCUMENT_PREFIXES = (
    "application/pdf",
    "application/msword",
    "application/rtf",
    "application/vnd.openxmlformats-officedocument",
    "application/vnd.oasis.opendocument",
    "application/vnd.ms-",
)
# What the session format of a harness holds as an attachment. The other two store a file of any type.
_ACCEPTED_TYPES: dict[HarnessId, frozenset[str]] = {
    "claude": _MODEL_IMAGES | {"application/pdf"},
    "codex": _MODEL_IMAGES | {"audio/wav", "audio/mpeg"},
}
_HARNESS_NAMES: dict[HarnessId, str] = {
    "claude": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "opencode": "OpenCode",
}


class CarriedFiles(NamedTuple):

    """

    Count of the attached files of one move by what became of them.

    """

    attached: int = 0
    as_text: int = 0
    left_out: int = 0


def classify_file(attachment: MediaAttachment) -> FileKind:

    """

    Sort an attached file into one of the kinds the settings name.


    Parameters
    ----------
    attachment : MediaAttachment
        File attached to a message or returned by a tool.


    Returns
    -------
    kind : FileKind
        `text` for anything a model can read as plain text, whatever its media type says about images.


    Raises
    ------
    None.

    """

    mime = attachment.mime_type.split(";", 1)[0].strip().lower()
    if mime.startswith("text/") or mime in _TEXT_TYPES or mime.endswith(("+json", "+xml")):
        return "text"
    if mime.startswith("image/"):
        return "images"
    if mime.startswith(_DOCUMENT_PREFIXES):
        return "documents"
    return "text" if mime == "application/octet-stream" and _decode_text(attachment) is not None else "other"


def _decode_text(attachment: MediaAttachment) -> str | None:
    try:
        text = base64.b64decode(attachment.base64_data, validate=True).decode("utf-8")
    except (binascii.Error, ValueError):
        return None
    return None if "\x00" in text else text


def read_text_file(attachment: MediaAttachment) -> str | None:

    """

    Read an attached file that holds text.


    Parameters
    ----------
    attachment : MediaAttachment
        File attached to a message or returned by a tool.


    Returns
    -------
    text : str | None
        Contents of the file, or `None` for a picture, a document, or text that is not UTF-8.


    Raises
    ------
    None.

    """

    return _decode_text(attachment) if classify_file(attachment) == "text" else None


def _file_name(attachment: MediaAttachment) -> str:
    name = " ".join((attachment.filename or "").split())
    return name or f"unnamed {attachment.mime_type}"


def file_note(name: str, reason: str) -> str:

    """

    Write the line that stands where a file was.


    Parameters
    ----------
    name : str
        Name of the file, or its media type where it has none.
    reason : str
        Why the file is missing.


    Returns
    -------
    note : str
        One line in square brackets.


    Raises
    ------
    None.

    """

    return f"[file not carried over: {name}, {reason}]"


def _place_files(
    attachments: tuple[MediaAttachment, ...], target: HarnessId, kinds: Collection[FileKind]
) -> tuple[tuple[MediaAttachment, ...], list[str], CarriedFiles]:
    kept: list[MediaAttachment] = []
    lines: list[str] = []
    as_text = 0
    accepted = _ACCEPTED_TYPES.get(target)
    for item in attachments:
        kind, name = classify_file(item), _file_name(item)
        if kind not in kinds:
            lines.append(file_note(name, "turned off in settings"))
        elif accepted is None or item.mime_type.lower() in accepted:
            kept.append(item)
        elif (text := read_text_file(item)) is not None:
            as_text += 1
            lines.append(f"[file: {name}]\n{text.rstrip()}\n[end of file]")
        else:
            lines.append(file_note(name, f"{_HARNESS_NAMES[target]} can't take this type ({item.mime_type})"))
    return tuple(kept), lines, CarriedFiles(len(kept), as_text, len(attachments) - len(kept) - as_text)


def _append(text: str, lines: list[str]) -> str:
    return "\n\n".join([*([text] if text else []), *lines])


def carry_files(
    session: CanonicalSession, target: HarnessId, kinds: Collection[FileKind]
) -> tuple[CanonicalSession, CarriedFiles]:

    """

    Fit the attached files of a session to what the target can hold and the user wants to carry.

    A file the target holds stays an attachment. A text file it does not hold becomes part of the message.
    Every other one leaves a note where it was.


    Parameters
    ----------
    session : CanonicalSession
        Session about to be written.
    target : HarnessId
        Harness that receives it.
    kinds : Collection[FileKind]
        Kinds of files to carry.


    Returns
    -------
    carried : tuple[CanonicalSession, CarriedFiles]
        Session with its files placed, and how many went which way.


    Raises
    ------
    None.

    """

    events: list[TimelineEvent] = []
    total = CarriedFiles()
    for event in session.events:
        if isinstance(event, UserMessageEvent) and event.attachments:
            kept, lines, count = _place_files(event.attachments, target, kinds)
            events.append(event.model_copy(update={"attachments": kept, "text": _append(event.text, lines)}))
        elif isinstance(event, ToolExchangeEvent) and event.output_attachments:
            kept, lines, count = _place_files(event.output_attachments, target, kinds)
            output = _append(event.output_text, lines)
            events.append(event.model_copy(update={"output_attachments": kept, "output_text": output}))
        else:
            events.append(event)
            continue
        total = CarriedFiles(*(before + now for before, now in zip(total, count, strict=True)))
    return session.model_copy(update={"events": tuple(events)}), total
