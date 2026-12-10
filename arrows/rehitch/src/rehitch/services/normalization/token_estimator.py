import base64
import math
import re
import struct

from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    InterruptedTurnEvent,
    MediaAttachment,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent

# Linear-time BPE-inspired pre-tokenizer splitting words, digit runs, indentation, symbols, and non-ASCII runs.
_TOKEN_RE = re.compile(
    r"(?P<word>[ _]?(?:[A-Z]?[a-z]+|[A-Z]+(?=[A-Z][a-z]|[^A-Za-z]|$)))"
    r"|(?P<num>[ _]?[0-9]+)"
    r"|(?P<ws>\r?\n[ \t]*|[ \t]+)"
    r"|(?P<punct> ?[\x00-\x08\x0b\x0c\x0e-\x1f!-/:-@\[-`{-~\x7f]+)"
    r"|(?P<non_ascii>[^\x00-\x7F]+)"
)

_HEADER_B64_PREFIX_CHARS = 65_536
_FALLBACK_ATTACHMENT_TOKENS = 512
_MIN_IMAGE_TOKENS = 256
_MAX_IMAGE_TOKENS = 1_600
_MAX_IMAGE_LONG_EDGE = 1_568
_PIXELS_PER_IMAGE_TOKEN = 750
_JPEG_SOF_MARKERS = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)


def _score_whitespace(segment: str) -> float:
    if "\n" in segment:
        spaces = len(segment) - (2 if segment.startswith("\r\n") else 1)
        return 1.0 + (max(0, spaces - 4) + 7) // 8
    if len(segment) > 1:
        return float((len(segment) + 3) // 4)
    return 0.0


def _score_non_ascii(segment: str) -> float:
    ext_latin = 0
    other_alpha = 0
    logographic = 0
    for ch in segment:
        codepoint = ord(ch)
        if codepoint <= 0x024F:
            ext_latin += 1
        elif codepoint < 0x2E80:
            other_alpha += 1
        else:
            logographic += 1
    total = 0.0
    if ext_latin:
        total += max(1.0, ext_latin * 0.35)
    if other_alpha:
        total += max(1.0, other_alpha * 0.55)
    if logographic:
        total += max(1.0, logographic * 0.95)
    return total


def _score_token_match(kind: str | None, segment: str) -> float:
    if kind == "word":
        length = len(segment) - (1 if segment[0] in " _" else 0)
        return 1.0 if length <= 8 else 1.0 + (length - 8) / 6.0
    if kind == "num":
        length = len(segment) - (1 if segment[0] in " _" else 0)
        return float((length + 2) // 3)
    if kind == "ws":
        return _score_whitespace(segment)
    if kind == "punct":
        length = len(segment) - (1 if segment[0] == " " else 0)
        return 1.0 if length <= 3 else 1.0 + (length - 3) / 1.6
    return _score_non_ascii(segment)


def estimate_text_tokens(text: str) -> int:

    """

    Estimate LLM context tokens for one plain-text string without external dependencies.


    Parameters
    ----------
    text : str
        Plain text or structured code payload sent to a model context window.


    Returns
    -------
    tokens : int
        Approximate BPE token count for `text`, or `0` when `text` is empty.


    Raises
    ------
    None.

    """

    if not text:
        return 0
    total = 0.0
    for match in _TOKEN_RE.finditer(text):
        total += _score_token_match(match.lastgroup, match.group())
    return max(1, math.ceil(total))


def _decode_header_prefix(base64_data: str) -> bytes:
    payload = base64_data
    if payload.startswith("data:"):
        _, _, remainder = payload.partition(",")
        payload = remainder
    truncated = len(payload) > _HEADER_B64_PREFIX_CHARS
    chunk = "".join(payload[:_HEADER_B64_PREFIX_CHARS].split())
    if not chunk:
        return b""
    if truncated:
        chunk = chunk[: (len(chunk) // 4) * 4]
    else:
        chunk += "=" * (-len(chunk) % 4)
    if not chunk:
        return b""
    try:
        return base64.b64decode(chunk, validate=False)
    except ValueError:
        return b""


def _parse_png_dimensions(header: bytes) -> tuple[int, int] | None:
    if len(header) >= 24 and header[:8] == b"\x89PNG\r\n\x1a\n" and header[12:16] == b"IHDR":
        width, height = struct.unpack_from(">II", header, 16)
        return int(width), int(height)
    return None


def _parse_gif_dimensions(header: bytes) -> tuple[int, int] | None:
    if len(header) >= 10 and header[:6] in (b"GIF87a", b"GIF89a"):
        width, height = struct.unpack_from("<HH", header, 6)
        return int(width), int(height)
    return None


def _parse_webp_dimensions(header: bytes) -> tuple[int, int] | None:
    if len(header) < 30 or header[:4] != b"RIFF" or header[8:12] != b"WEBP":
        return None
    chunk_type = header[12:16]
    if chunk_type == b"VP8 " and header[23:26] == b"\x9d\x01\x2a":
        raw_w, raw_h = struct.unpack_from("<HH", header, 26)
        return int(raw_w & 0x3FFF), int(raw_h & 0x3FFF)
    if chunk_type == b"VP8L" and header[20] == 0x2F:
        bits = struct.unpack_from("<I", header, 21)[0]
        return int((bits & 0x3FFF) + 1), int(((bits >> 14) & 0x3FFF) + 1)
    if chunk_type == b"VP8X":
        width = int.from_bytes(header[24:27], "little") + 1
        height = int.from_bytes(header[27:30], "little") + 1
        return width, height
    return None


def _next_jpeg_marker(header: bytes, pos: int) -> tuple[int, int] | None:
    limit = len(header)
    while pos < limit and header[pos] != 0xFF:
        pos += 1
    while pos < limit and header[pos] == 0xFF:
        pos += 1
    if pos >= limit:
        return None
    return header[pos], pos + 1


def _parse_jpeg_dimensions(header: bytes) -> tuple[int, int] | None:
    if len(header) < 4 or header[:2] != b"\xff\xd8":
        return None
    pos = 2
    limit = len(header)
    while pos + 1 < limit:
        found = _next_jpeg_marker(header, pos)
        if found is None:
            break
        marker, pos = found
        if marker in (0xD9, 0xDA):
            break
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            continue
        if pos + 2 > limit:
            break
        segment_len = struct.unpack_from(">H", header, pos)[0]
        if segment_len < 2 or pos + segment_len > limit:
            break
        if marker in _JPEG_SOF_MARKERS and segment_len >= 7:
            height, width = struct.unpack_from(">HH", header, pos + 3)
            return int(width), int(height)
        pos += segment_len
    return None


def _extract_image_dimensions(header: bytes) -> tuple[int, int] | None:
    for parser in (
        _parse_png_dimensions,
        _parse_gif_dimensions,
        _parse_webp_dimensions,
        _parse_jpeg_dimensions,
    ):
        dims = parser(header)
        if dims is not None:
            width, height = dims
            if width > 0 and height > 0:
                return width, height
            return None
    return None


def estimate_attachment_tokens(attachment: MediaAttachment) -> int:

    """

    Estimate vision or media context tokens for one inline binary attachment.


    Parameters
    ----------
    attachment : MediaAttachment
        Inline binary media payload attached to a message or tool output.


    Returns
    -------
    tokens : int
        Dimension-scaled vision token estimate for recognized PNG, JPEG, GIF, or WebP headers,
        or a conservative fixed fallback when image dimensions cannot be decoded.


    Raises
    ------
    None.

    """

    if not attachment.mime_type.lower().startswith("image/"):
        return _FALLBACK_ATTACHMENT_TOKENS
    header = _decode_header_prefix(attachment.base64_data)
    dims = _extract_image_dimensions(header)
    if dims is None:
        return _FALLBACK_ATTACHMENT_TOKENS
    width, height = dims
    long_edge = max(width, height)
    if long_edge > _MAX_IMAGE_LONG_EDGE:
        scale = _MAX_IMAGE_LONG_EDGE / long_edge
        width = max(1, int(round(width * scale)))
        height = max(1, int(round(height * scale)))
    raw_tokens = (width * height + _PIXELS_PER_IMAGE_TOKEN - 1) // _PIXELS_PER_IMAGE_TOKEN
    return max(_MIN_IMAGE_TOKENS, min(_MAX_IMAGE_TOKENS, raw_tokens))


def _extract_conversation_payload(
    event: TimelineEvent,
) -> tuple[tuple[str, ...], int, tuple[MediaAttachment, ...]] | None:
    if isinstance(event, UserMessageEvent):
        return (event.text,), 4, event.attachments
    if isinstance(event, AssistantMessageEvent):
        return (event.text,), 4, ()
    if isinstance(event, ReasoningSummaryEvent):
        return (event.summary_text,), 4, ()
    if isinstance(event, ToolExchangeEvent):
        return (event.tool_name, event.arguments_json, event.output_text), 12, event.output_attachments
    return None


def _extract_auxiliary_payload(
    event: TimelineEvent,
) -> tuple[tuple[str, ...], int, tuple[MediaAttachment, ...]]:
    if isinstance(event, StateSwitchEvent):
        return (event.switch_type, event.previous_value or "", event.new_value), 8, ()
    if isinstance(event, SubagentRunEvent):
        step_parts = tuple(
            text
            for step in event.tool_steps
            for text in (step.tool_name, step.arguments_preview, step.output_preview)
        )
        return (event.role_or_name, event.prompt, event.final_output, *step_parts), 12, ()
    if isinstance(event, ArtifactSnapshotEvent):
        todo_parts = tuple(item.content for item in event.todo_items)
        return (event.title, event.content, *todo_parts), 8, ()
    if isinstance(event, MemorySnapshotEvent):
        return (event.title, event.content), 8, ()
    if isinstance(event, CompactionEvent):
        return (event.summary_text, event.recent_context, event.archive_path or ""), 8, ()
    if isinstance(event, InterruptedTurnEvent):
        return (event.reason, event.partial_tool_name or "", event.partial_user_preview or ""), 8, ()
    return (), 4, ()


def estimate_event_tokens(event: TimelineEvent) -> int:

    """

    Estimate target context tokens consumed by one canonical timeline event.


    Parameters
    ----------
    event : TimelineEvent
        Canonical timeline event to measure offline.


    Returns
    -------
    tokens : int
        Offline token estimate computed from model-visible text fields, message framing, and
        image attachment dimensions without counting internal provenance metadata.


    Raises
    ------
    None.

    """

    extracted = _extract_conversation_payload(event)
    if extracted is None:
        extracted = _extract_auxiliary_payload(event)
    text_parts, framing_tokens, attachments = extracted
    text_tokens = sum(estimate_text_tokens(part) for part in text_parts if part)
    attachment_tokens = sum(estimate_attachment_tokens(item) for item in attachments)
    return max(1, text_tokens + framing_tokens + attachment_tokens)
