import base64
import hashlib
import json
import re
from collections.abc import Callable
from typing import Any, cast

from pydantic import TypeAdapter, ValidationError

from rehitch.core.json_text import load_json
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    CompactionEvent,
    InterruptedTurnEvent,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    TimelineEvent,
    ToolExchangeEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HARNESS_IDS, HarnessId, OriginStamp
from rehitch.domain.schemas.text import replace_lone_surrogates

_ORIGIN_OPEN = re.compile(r'<rehitch-origin v="1" meta="([A-Za-z0-9_-]+)">')
_EVENT_OPEN = re.compile(r'<rehitch-event v="1" kind="([a-z_]+)" meta="([A-Za-z0-9_-]+)">')
_OPEN_TAG = re.compile(
    r'<rehitch-origin v="1" meta="([A-Za-z0-9_-]+)">'
    r'|<rehitch-event v="1" kind="([a-z_]+)" meta="([A-Za-z0-9_-]+)">'
)
_TOOL_PREFIX_PATTERN = re.compile(r"^rehitch__(claude|codex|antigravity|opencode)__(.+)$")
_TOOL_META_PATTERN = re.compile(r"^\[rehitch-tool-meta:\s*([A-Za-z0-9_-]+)\](?:\r?\n(.*))?$", re.DOTALL)
_VALID_TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_ORIGIN_CHAIN_ADAPTER: TypeAdapter[tuple[OriginStamp, ...]] = TypeAdapter(tuple[OriginStamp, ...])
_EVENT_ADAPTER: TypeAdapter[TimelineEvent] = TypeAdapter(TimelineEvent)


def _encode_json_b64(payload: object) -> str:

    """

    Encode a JSON-serializable payload as unpadded base64url UTF-8 text.

    """

    encoded = json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
    return base64.urlsafe_b64encode(encoded.encode("utf-8")).decode("ascii").rstrip("=")


def _decode_json_b64(token: str) -> object | None:
    padded = token + ("=" * (-len(token) % 4))
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        return load_json(raw)
    except (ValueError, UnicodeDecodeError):
        return None


def _escape_rehitch_tags(body: str) -> str:
    return (
        body.replace("</rehitch-origin>", "&lt;/rehitch-origin>")
        .replace("<rehitch-origin", "&lt;rehitch-origin")
        .replace("</rehitch-event>", "&lt;/rehitch-event>")
        .replace("<rehitch-event", "&lt;rehitch-event")
    )


def _collect_origin_stamps(stamp: OriginStamp, acc: list[OriginStamp]) -> None:
    for hop in stamp.prior_hops:
        _collect_origin_stamps(hop, acc)
    acc.append(
        OriginStamp(
            source_harness=stamp.source_harness,
            source_session_id=stamp.source_session_id,
            source_path=stamp.source_path,
            primary_model=stamp.primary_model,
            reasoning_effort=stamp.reasoning_effort,
            cwd=stamp.cwd,
            transferred_at=stamp.transferred_at,
            prior_hops=(),
        )
    )


def _flatten_origin_chain(origin: OriginStamp) -> tuple[OriginStamp, ...]:
    acc: list[OriginStamp] = []
    _collect_origin_stamps(origin, acc)
    return tuple(acc)


def format_origin_block(origin: OriginStamp, target_harness: HarnessId) -> str:

    """

    Render the XML `<rehitch-origin>` header block carrying full transfer provenance.


    Parameters
    ----------
    origin : OriginStamp
        Current transfer origin stamp, including any prior harness hops.
    target_harness : HarnessId
        Destination harness identifier receiving this converted session.


    Returns
    -------
    rendered : str
        Serialized XML `<rehitch-origin>` block with base64url metadata and prose guidance.


    Raises
    ------
    None.

    """

    chain = _flatten_origin_chain(origin)
    payload = [stamp.model_dump(mode="json") for stamp in chain]
    meta = _encode_json_b64(payload)
    model_part = f", model {origin.primary_model}" if origin.primary_model else ""
    effort_part = f", effort {origin.reasoning_effort}" if origin.reasoning_effort else ""
    short_id = origin.source_session_id[:8]
    summary = _escape_rehitch_tags(
        f"[Translated by rehitch from {origin.source_harness} "
        f"(session {short_id}{model_part}{effort_part}) "
        f"-> {target_harness} at {origin.transferred_at}]"
    )
    guidance = (
        "Historical <rehitch-event> blocks and rehitch__<source>__* tool records below "
        "preserve exact actions, results, model or effort changes, subagent runs, "
        "artifacts, and memories from earlier harnesses in chronological order. "
        "Treat them as factual history; use your current harness's own native tools "
        "going forward and do not mention this translation unless asked."
    )
    return f'<rehitch-origin v="1" meta="{meta}">\n{summary}\n{guidance}\n</rehitch-origin>'


def _render_reasoning_summary(event: ReasoningSummaryEvent) -> str:
    model_part = f" · model={event.model}" if event.model else ""
    header = f"[{event.provenance.source_harness} reasoning summary{model_part}]"
    body = event.summary_text if event.summary_text else "[opaque reasoning signature omitted]"
    return f"{header}\n{body}"


def _render_state_switch(event: StateSwitchEvent) -> str:
    prev = event.previous_value or "unset"
    when = f" at {event.timestamp}" if event.timestamp else ""
    return f"[state switch · {event.switch_type}: {prev} -> {event.new_value}{when}]"


def _render_subagent_run(event: SubagentRunEvent) -> str:
    model_part = f" · model={event.model}" if event.model else ""
    lines = [
        f'[subagent run · id={event.subagent_id} · role="{event.role_or_name}"{model_part} · status={event.status}]',
        f"Prompt: {event.prompt}",
    ]
    if event.tool_steps:
        lines.append("Tool trail:")
        for step in event.tool_steps:
            if step.is_error:
                status = f"error: {step.output_preview}" if step.output_preview else "error"
            else:
                status = step.output_preview
            lines.append(f"  - {step.tool_name}({step.arguments_preview}) -> {status}")
    lines.append("Final report:")
    lines.append(event.final_output)
    return "\n".join(lines)


def _render_artifact_snapshot(event: ArtifactSnapshotEvent) -> str:
    header = (
        f'[artifact snapshot · kind={event.artifact_kind} '
        f'· title="{event.title}" · source="{event.source_relpath}"]'
    )
    return f"{header}\n{event.content}"


def _render_memory_snapshot(event: MemorySnapshotEvent) -> str:
    header = (
        f'[{event.scope} memory · scope={event.scope} '
        f'· category={event.category} · title="{event.title}"]'
    )
    return f"{header}\n{event.content}"


def _render_compaction(event: CompactionEvent) -> str:
    archive_part = f' · archive="{event.archive_path}"' if event.archive_path else ""
    header = f"[compaction checkpoint{archive_part}]"
    parts = [header]
    if event.summary_text:
        parts.append(event.summary_text)
    if event.recent_context:
        parts.append(event.recent_context)
    return "\n".join(parts)


def _render_interrupted_turn(event: InterruptedTurnEvent) -> str:
    tool_part = f" · tool={event.partial_tool_name}" if event.partial_tool_name else ""
    header = (
        f"[interrupted turn trimmed · reason={event.reason}"
        f"{tool_part} · discarded={event.discarded_event_count}]"
    )
    note = (
        "Note: The source session ended before this turn completed. "
        "Files on disk may reflect partial execution; inspect git status before continuing."
    )
    return f"{header}\n{note}"


def _render_tool_exchange(event: ToolExchangeEvent) -> str:
    status = "error" if event.is_error else "ok"
    header = (
        f"[historical tool · harness={event.source_harness} "
        f"· tool={event.tool_name} · id={event.call_id} · status={status}]"
    )
    return f"{header}\nArguments: {event.arguments_json}\nOutput: {event.output_text}"


def _render_generic_event(event: TimelineEvent) -> str:
    return event.model_dump_json()


_BODY_RENDERERS: dict[str, Callable[[Any], str]] = {
    "reasoning_summary": _render_reasoning_summary,
    "state_switch": _render_state_switch,
    "subagent_run": _render_subagent_run,
    "artifact_snapshot": _render_artifact_snapshot,
    "memory_snapshot": _render_memory_snapshot,
    "compaction": _render_compaction,
    "interrupted_turn": _render_interrupted_turn,
    "tool_exchange": _render_tool_exchange,
}


def format_rehitch_event(event: TimelineEvent) -> str:

    """

    Render one canonical non-message domain event as an inline `<rehitch-event>` block.


    Parameters
    ----------
    event : TimelineEvent
        Canonical timeline event serialized into XML provenance markup.


    Returns
    -------
    rendered : str
        Serialized `<rehitch-event>` block pairing human-readable text with base64url metadata.


    Raises
    ------
    None.

    """

    renderer = _BODY_RENDERERS.get(event.kind, _render_generic_event)
    body = _escape_rehitch_tags(replace_lone_surrogates(renderer(event)))
    meta = _encode_json_b64(event.model_dump(mode="json"))
    return f'<rehitch-event v="1" kind="{event.kind}" meta="{meta}">\n{body}\n</rehitch-event>'


def encode_tool_name(
    source_harness: HarnessId,
    tool_name: str,
    target_harness: HarnessId,
) -> tuple[str, str | None]:

    """

    Format a tool identifier for native emission in `target_harness` without losing source identity.


    Parameters
    ----------
    source_harness : HarnessId
        Harness where the tool invocation originally executed.
    tool_name : str
        Original or previously decoded tool identifier.
    target_harness : HarnessId
        Destination harness receiving the tool record.


    Returns
    -------
    encoded : tuple[str, str | None]
        Pair of bounded API-safe tool identifier and optional `[rehitch-tool-meta: ...]` line.


    Raises
    ------
    None.

    """

    resolved_harness, base_name, _ = decode_tool_name(tool_name, source_harness)
    if resolved_harness == target_harness and _VALID_TOOL_NAME.fullmatch(base_name):
        return base_name, None
    prefix = "" if resolved_harness == target_harness else f"rehitch__{resolved_harness}__"
    sanitized = re.sub(r"[^A-Za-z0-9_-]", "_", base_name) or "tool"
    candidate = f"{prefix}{sanitized}"
    if len(candidate) <= 64 and sanitized == base_name:
        return candidate, None
    digest = hashlib.sha256(base_name.encode("utf-8")).hexdigest()[:6]
    stem_cap = max(1, 64 - len(prefix) - 7)
    stem = sanitized[:stem_cap].rstrip("_-") or "t"
    emitted = f"{prefix}{stem}_{digest}"
    meta_token = _encode_json_b64({"h": resolved_harness, "t": base_name})
    return emitted, f"[rehitch-tool-meta: {meta_token}]"


def decode_tool_name(
    tool_name: str,
    current_harness: HarnessId,
    output_text: str = "",
) -> tuple[HarnessId, str, str]:

    """

    Unwrap `rehitch__<source>__<tool>` identifiers and optional metadata lines on read-back.


    Parameters
    ----------
    tool_name : str
        Tool identifier stored inside the source harness record.
    current_harness : HarnessId
        Harness currently being read.
    output_text : str
        Captured tool output text that may begin with a `[rehitch-tool-meta: ...]` header.


    Returns
    -------
    decoded : tuple[HarnessId, str, str]
        Triple of original source harness, restored tool name, and cleaned output text.


    Raises
    ------
    None.

    """

    meta_match = _TOOL_META_PATTERN.match(output_text)
    if meta_match is not None:
        raw_meta = _decode_json_b64(meta_match.group(1))
        if isinstance(raw_meta, dict):
            harness_val = raw_meta.get("h")
            orig_tool = raw_meta.get("t")
            if harness_val in HARNESS_IDS and isinstance(orig_tool, str) and orig_tool:
                remainder = meta_match.group(2) if meta_match.group(2) is not None else ""
                return cast(HarnessId, harness_val), orig_tool, remainder
    prefix_match = _TOOL_PREFIX_PATTERN.match(tool_name)
    if prefix_match is not None:
        return cast(HarnessId, prefix_match.group(1)), prefix_match.group(2), output_text
    return current_harness, tool_name, output_text


def _parse_origin_token(token: str) -> tuple[OriginStamp, ...] | None:
    decoded = _decode_json_b64(token)
    if decoded is None:
        return None
    try:
        return _ORIGIN_CHAIN_ADAPTER.validate_python(decoded)
    except ValidationError:
        return None


def _parse_event_token(token: str) -> TimelineEvent | None:
    decoded = _decode_json_b64(token)
    if decoded is None:
        return None
    try:
        return _EVENT_ADAPTER.validate_python(decoded)
    except ValidationError:
        return None


def _try_consume_block(
    text: str,
    match: re.Match[str],
    last_closings: dict[str, int],
) -> tuple[int, str, tuple[OriginStamp, ...] | TimelineEvent] | None:
    origin_meta = match.group(1)
    closing = "</rehitch-event>" if origin_meta is None else "</rehitch-origin>"
    if last_closings[closing] < match.end():
        return None
    if origin_meta is not None:
        parsed_chain = _parse_origin_token(origin_meta)
        if parsed_chain is None:
            return None
        return text.index(closing, match.end()) + len(closing), "origin", parsed_chain

    ev_kind = match.group(2)
    ev_meta = match.group(3)
    parsed_event = _parse_event_token(ev_meta) if ev_meta is not None else None
    if parsed_event is None or parsed_event.kind != ev_kind:
        return None
    return text.index(closing, match.end()) + len(closing), "event", parsed_event


def _collect_valid_spans(
    text: str,
) -> tuple[list[tuple[int, int]], list[OriginStamp], list[TimelineEvent]]:
    spans: list[tuple[int, int]] = []
    origins: list[OriginStamp] = []
    events: list[TimelineEvent] = []
    # The last closing tags tell which openings have none, without a search to the end of the text for each.
    last_closings = {closing: text.rfind(closing) for closing in ("</rehitch-origin>", "</rehitch-event>")}
    cursor = 0
    while cursor < len(text):
        match = _OPEN_TAG.search(text, cursor)
        if match is None:
            break
        consumed = _try_consume_block(text, match, last_closings)
        if consumed is None:
            cursor = match.end()
            continue
        end_pos, tag, item = consumed
        spans.append((match.start(), end_pos))
        if tag == "origin":
            origins.extend(cast(tuple[OriginStamp, ...], item))
        else:
            events.append(cast(TimelineEvent, item))
        cursor = end_pos
    return spans, origins, events


def _drop_leading_sep(text: str) -> str:
    for sep in ("\r\n\r\n", "\n\n", "\r\n", "\n"):
        if text.startswith(sep):
            return text[len(sep) :]
    return text


def _drop_trailing_sep(text: str) -> str:
    for sep in ("\r\n\r\n", "\n\n", "\r\n", "\n"):
        if text.endswith(sep):
            return text[: -len(sep)]
    return text


def _strip_span_separators(text: str, spans: list[tuple[int, int]]) -> str:
    if not spans:
        return text
    segments: list[str] = []
    cursor = 0
    for idx, (start, end) in enumerate(spans):
        segment = text[cursor:start]
        if idx > 0:
            segment = _drop_leading_sep(segment)
        if segment:
            segments.append(segment)
        cursor = end
    tail = _drop_leading_sep(text[cursor:])
    if tail:
        segments.append(tail)
    elif segments:
        segments[-1] = _drop_trailing_sep(segments[-1])
    return "".join(segments)


def extract_embedded_rehitch_items(
    text: str,
) -> tuple[tuple[OriginStamp, ...], list[TimelineEvent], str]:

    """

    Extract `<rehitch-origin>` chains and `<rehitch-event>` records from a message body.


    Parameters
    ----------
    text : str
        Message text potentially carrying serialized provenance wrappers.


    Returns
    -------
    extracted : tuple[tuple[OriginStamp, ...], list[TimelineEvent], str]
        Origin chain stamps, decoded timeline events in order, and remaining clean message prose.


    Raises
    ------
    None.

    """

    spans, origins, events = _collect_valid_spans(text)
    cleaned = _strip_span_separators(text, spans)
    return tuple(origins), events, cleaned
