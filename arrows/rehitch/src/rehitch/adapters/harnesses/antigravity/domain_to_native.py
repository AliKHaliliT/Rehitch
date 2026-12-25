import json
import sqlite3
import tempfile
import uuid
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import path_to_file_uri
from rehitch.adapters.harnesses.antigravity.brain_io import StagedAttachment, stage_attachment
from rehitch.adapters.harnesses.antigravity.proto_wire import (
    decode_fields,
    field_bytes,
    field_text,
    field_varint,
    first_bytes,
    first_text,
)
from rehitch.core.json_text import load_json
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    MediaAttachment,
    ReasoningSummaryEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.formatting import encode_tool_name, format_origin_block, format_rehitch_event

STEP_USER_INPUT = 14
STEP_PLANNER_RESPONSE = 15
STEP_CHECKPOINT = 23
STEP_GENERIC = 132
STATUS_DONE = 3
STATUS_ERROR = 4
PROJECT_ID = "default-cli-project"
# agy sends the prompts a checkpoint lists to the model, so hundreds of them must not outgrow the session itself.
MAX_PROMPT_CHARS = 2_048
MAX_CHECKPOINT_PROMPT_CHARS = 40_000
CONVERSATION_DB_USER_VERSION = 1

_DDL = """
CREATE TABLE trajectory_meta (
    trajectory_id TEXT PRIMARY KEY,
    cascade_id TEXT NOT NULL,
    trajectory_type INTEGER NOT NULL,
    source INTEGER NOT NULL
);
CREATE TABLE steps (
    idx INTEGER PRIMARY KEY,
    step_type INTEGER NOT NULL DEFAULT 0,
    status INTEGER NOT NULL DEFAULT 0,
    has_subtrajectory NUMERIC NOT NULL DEFAULT false,
    metadata BLOB,
    error_details BLOB,
    permissions BLOB,
    task_details BLOB,
    render_info BLOB,
    step_payload BLOB,
    step_format INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_steps_status ON steps(status);
CREATE INDEX idx_steps_step_type ON steps(step_type);
CREATE TABLE gen_metadata (
    idx INTEGER PRIMARY KEY,
    data BLOB,
    size INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE executor_metadata (
    idx INTEGER PRIMARY KEY,
    data BLOB
);
CREATE TABLE parent_references (
    idx INTEGER PRIMARY KEY,
    data BLOB
);
CREATE TABLE trajectory_metadata_blob (
    id TEXT PRIMARY KEY DEFAULT "main",
    data BLOB
);
CREATE TABLE battle_mode_infos (
    idx INTEGER PRIMARY KEY,
    data BLOB
);
"""


@dataclass(frozen=True, slots=True)
class BuiltAntigravityDb:

    """

    Serialized Antigravity conversation database bytes paired with summary and brain payloads.

    """

    db_bytes: bytes
    trajectory_id: str
    meta_blob: bytes
    step_count: int
    last_user_idx: int
    preview: str
    memories: list[MemorySnapshotEvent]
    artifacts: list[ArtifactSnapshotEvent]
    attachments: tuple[StagedAttachment, ...]


def parse_timestamp_parts(timestamp: str | None) -> tuple[int, int]:

    """

    Parse an optional ISO-8601 timestamp into protobuf `(seconds, nanoseconds)` UTC integers.


    Parameters
    ----------
    timestamp : str | None
        Optional ISO-8601 or SQLite UTC timestamp string; defaults to current UTC time.


    Returns
    -------
    parts : tuple[int, int]
        Whole UTC epoch seconds and fractional nanoseconds in `[0, 999_999_999]`.


    Raises
    ------
    None.

    """

    dt: datetime | None = None
    if timestamp:
        try:
            parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
            dt = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
        except ValueError:
            dt = None
    if dt is None:
        dt = datetime.now(UTC)
    epoch = dt.timestamp()
    seconds = int(epoch)
    nanos = dt.microsecond * 1_000
    return seconds, nanos


def build_timestamp_proto(timestamp: str | None) -> bytes:

    """

    Encode a UTC timestamp into Google `Timestamp` protobuf wire bytes (`field 1` sec, `field 2` nanos).


    Parameters
    ----------
    timestamp : str | None
        Optional ISO-8601 or SQLite timestamp string.


    Returns
    -------
    encoded : bytes
        Wire-encoded protobuf Timestamp message.


    Raises
    ------
    None.

    """

    seconds, nanos = parse_timestamp_parts(timestamp)
    encoded = field_varint(1, max(0, seconds))
    if nanos > 0:
        encoded += field_varint(2, nanos)
    return encoded


def build_workspace_proto(ws_uri: str, git_branch: str | None = None) -> bytes:

    """

    Encode an Antigravity workspace entry (`uri`, `git_root_uri`, remote, optional `branch`).


    Parameters
    ----------
    ws_uri : str
        Canonical `file://` workspace URI.
    git_branch : str | None
        Optional active git branch name stored in field 4.


    Returns
    -------
    encoded : bytes
        Wire-encoded protobuf workspace message matching `agy` 1.5.31.


    Raises
    ------
    None.

    """

    encoded = field_text(1, ws_uri) + field_text(2, ws_uri) + field_text(3, "")
    if git_branch:
        encoded += field_text(4, git_branch)
    return encoded


def _build_trajectory_metadata_blob(
    conversation_id: str,
    cwd: str,
    timestamp: str | None,
    git_branch: str | None = None,
) -> bytes:
    ws_uri = path_to_file_uri(cwd)
    ws_blob = build_workspace_proto(ws_uri, git_branch)
    ts_blob = build_timestamp_proto(timestamp)
    return (
        field_bytes(1, ws_blob)
        + field_bytes(2, ts_blob)
        + field_text(3, str(uuid.uuid4()))
        + field_text(6, conversation_id)
        + field_text(7, ws_uri)
        + field_text(18, PROJECT_ID)
        + field_varint(25, 2)
    )


def _step_reference_meta(trajectory_id: str, idx: int, conversation_id: str) -> bytes:
    return (
        field_text(1, trajectory_id)
        + field_varint(2, idx)
        + field_varint(3, 4)
        + field_text(4, conversation_id)
    )


def _parse_args_dict(arguments_json: str) -> dict[str, object]:
    try:
        parsed = load_json(arguments_json)
        return parsed if isinstance(parsed, dict) else {"raw_input": arguments_json}
    except json.JSONDecodeError:
        return {"raw_input": arguments_json}


def _arg_value_text(value: object) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class _AgyWriterState:
    def __init__(
        self,
        target_session_id: str,
        trajectory_id: str,
        origin: OriginStamp,
        attachments_dir: Path,
    ) -> None:
        self.target_session_id = target_session_id
        self.trajectory_id = trajectory_id
        self.origin_block = format_origin_block(origin, "antigravity")
        self.attachments_dir = attachments_dir
        self.origin_emitted = False
        self.inline_buffer: list[str] = []
        self.step_rows: list[tuple[int, int, int, bytes | None, bytes]] = []
        self.text_steps: list[tuple[int, int]] = []
        self.staged_attachments: list[StagedAttachment] = []
        self.user_prompts: list[str] = []
        self.first_user_preview = ""
        self.last_user_idx = 0

    def _consume_prefix(self) -> list[str]:
        parts: list[str] = []
        if not self.origin_emitted:
            parts.append(self.origin_block)
            self.origin_emitted = True
        if self.inline_buffer:
            parts.extend(self.inline_buffer)
            self.inline_buffer.clear()
        return parts

    def _stage_attachments(self, attachments: Sequence[MediaAttachment]) -> list[str]:
        markers: list[str] = []
        for att in attachments:
            staged, marker = stage_attachment(att, len(self.staged_attachments), self.attachments_dir)
            if staged is not None:
                self.staged_attachments.append(staged)
            markers.append(marker)
        return markers

    def _append_step(
        self,
        step_type: int,
        status: int,
        payload: bytes,
        metadata: bytes | None = None,
    ) -> int:
        idx = len(self.step_rows)
        self.step_rows.append((idx, step_type, status, metadata, payload))
        return idx

    def emit_user(self, ev: UserMessageEvent) -> None:
        prefix = self._consume_prefix()
        att_markers = self._stage_attachments(ev.attachments)
        body_parts = [part for part in (ev.text, *att_markers) if part]
        body_text = "\n".join(body_parts)
        full_text = "\n\n".join([*prefix, body_text]) if prefix and body_text else ("\n\n".join(prefix) if prefix else body_text)
        if ev.text.strip():
            self.user_prompts.append(ev.text.strip())
        if not self.first_user_preview:
            self.first_user_preview = (ev.text or body_text)[:240]
        idx = len(self.step_rows)
        ref = _step_reference_meta(self.trajectory_id, idx, self.target_session_id)
        meta = field_bytes(20, ref)
        inner = field_text(2, full_text)
        payload = (
            field_varint(1, STEP_USER_INPUT)
            + field_varint(4, STATUS_DONE)
            + field_bytes(5, meta)
            + field_bytes(19, inner)
        )
        self._append_step(STEP_USER_INPUT, STATUS_DONE, payload, meta)
        self.text_steps.append((idx, STEP_USER_INPUT))
        self.last_user_idx = idx

    def emit_assistant(self, ev: AssistantMessageEvent) -> None:
        prefix = self._consume_prefix()
        full_text = "\n\n".join([*prefix, ev.text]) if prefix else ev.text
        idx = len(self.step_rows)
        ref = _step_reference_meta(self.trajectory_id, idx, self.target_session_id)
        meta = field_bytes(20, ref)
        inner = field_text(1, full_text) + field_text(6, str(uuid.uuid4()))
        payload = (
            field_varint(1, STEP_PLANNER_RESPONSE)
            + field_varint(4, STATUS_DONE)
            + field_bytes(5, meta)
            + field_bytes(20, inner)
        )
        self._append_step(STEP_PLANNER_RESPONSE, STATUS_DONE, payload, meta)
        self.text_steps.append((idx, STEP_PLANNER_RESPONSE))

    def emit_compaction(self, ev: CompactionEvent) -> None:
        body_parts: list[str] = []
        if ev.summary_text:
            body_parts.append(ev.summary_text)
        if ev.recent_context:
            body_parts.append(ev.recent_context)
        body = "\n\n".join(body_parts)
        if ev.archive_path and ev.archive_path not in body:
            body = f"{body}\n\nArchive: {ev.archive_path}" if body else f"Archive: {ev.archive_path}"
        if not body:
            body = "Conversation compacted"

        idx = len(self.step_rows)
        ref = _step_reference_meta(self.trajectory_id, idx, self.target_session_id)
        ts_proto = build_timestamp_proto(ev.timestamp)
        meta = field_bytes(1, ts_proto) + field_bytes(8, ts_proto) + field_bytes(20, ref)
        listed: list[str] = []
        room = MAX_CHECKPOINT_PROMPT_CHARS
        for prompt in reversed(self.user_prompts):
            room -= len(prompt[:MAX_PROMPT_CHARS])
            if room < 0:
                break
            listed.append(prompt[:MAX_PROMPT_CHARS])
        prompt_fields = b"".join(field_bytes(30, field_text(1, prompt)) for prompt in reversed(listed))
        cp_payload = (
            field_text(5, body)
            + field_varint(12, idx)
            + field_varint(24, 0 if ev.auto else 1)
            + field_varint(27, 0)
            + field_text(28, uuid.uuid4().hex)
            + field_text(29, uuid.uuid4().hex)
            + prompt_fields
        )
        payload = (
            field_varint(1, STEP_CHECKPOINT)
            + field_varint(4, STATUS_DONE)
            + field_bytes(5, meta)
            + field_bytes(30, cp_payload)
        )
        self._append_step(STEP_CHECKPOINT, STATUS_DONE, payload, meta)

    def emit_tool(self, ev: ToolExchangeEvent) -> None:
        encoded_name, tool_meta_header = encode_tool_name(ev.source_harness, ev.tool_name, "antigravity")
        call_proto = field_text(1, ev.call_id) + field_text(2, encoded_name) + field_text(3, ev.arguments_json)

        call_idx = len(self.step_rows)
        call_ref = _step_reference_meta(self.trajectory_id, call_idx, self.target_session_id)
        call_meta = field_bytes(20, call_ref)
        prefix = self._consume_prefix() if self.inline_buffer else []
        preamble_field = field_text(1, "\n\n".join(prefix)) if prefix else b""
        call_inner = preamble_field + field_text(6, str(uuid.uuid4())) + field_bytes(7, call_proto)
        call_payload = (
            field_varint(1, STEP_PLANNER_RESPONSE)
            + field_varint(4, STATUS_DONE)
            + field_bytes(5, call_meta)
            + field_bytes(20, call_inner)
        )
        self._append_step(STEP_PLANNER_RESPONSE, STATUS_DONE, call_payload, call_meta)

        res_idx = len(self.step_rows)
        res_ref = _step_reference_meta(self.trajectory_id, res_idx, self.target_session_id)
        res_meta = field_bytes(4, call_proto) + field_bytes(20, res_ref)

        args_blobs = b"".join(
            field_bytes(1, field_text(1, k) + field_text(2, _arg_value_text(v)))
            for k, v in _parse_args_dict(ev.arguments_json).items()
        )
        att_markers = self._stage_attachments(ev.output_attachments)
        out_parts = [part for part in (tool_meta_header, ev.output_text, *att_markers) if part]
        out_body = "\n".join(out_parts)
        res_inner = field_text(1, out_body) + field_bytes(
            2, field_text(1, "rehitch_call_id") + field_text(2, ev.call_id)
        )
        generic_inner = args_blobs + field_bytes(2, res_inner)
        status = STATUS_ERROR if ev.is_error else STATUS_DONE
        generic_payload = (
            field_varint(1, STEP_GENERIC)
            + field_varint(4, status)
            + field_bytes(5, res_meta)
            + field_bytes(140, generic_inner)
        )
        self._append_step(STEP_GENERIC, status, generic_payload, res_meta)

    def emit_event(
        self,
        ev: TimelineEvent,
        memories: list[MemorySnapshotEvent],
        artifacts: list[ArtifactSnapshotEvent],
    ) -> None:
        if isinstance(ev, UserMessageEvent):
            self.emit_user(ev)
        elif isinstance(ev, AssistantMessageEvent):
            self.emit_assistant(ev)
        elif isinstance(ev, ToolExchangeEvent):
            self.emit_tool(ev)
        elif isinstance(ev, CompactionEvent):
            self.emit_compaction(ev)
        elif isinstance(ev, ReasoningSummaryEvent):
            if ev.summary_text:
                self.inline_buffer.append(format_rehitch_event(ev))
        else:
            if isinstance(ev, MemorySnapshotEvent):
                memories.append(ev)
            elif isinstance(ev, ArtifactSnapshotEvent):
                artifacts.append(ev)
            self.inline_buffer.append(format_rehitch_event(ev))

    def flush_trailing_inline(self) -> None:
        if not self.inline_buffer:
            return
        payload_suffix = "\n\n".join(self._consume_prefix())
        if not self.text_steps:
            return
        target_idx, stype = self.text_steps[-1]
        idx, step_type, status, metadata, raw_payload = self.step_rows[target_idx]
        fields = decode_fields(raw_payload)
        if stype == STEP_USER_INPUT:
            inner = decode_fields(first_bytes(fields, 19) or b"")
            old = first_text(inner, 2) or ""
            new_inner = field_text(2, f"{old}\n\n{payload_suffix}" if old else payload_suffix)
            new_payload = (
                field_varint(1, step_type)
                + field_varint(4, status)
                + (field_bytes(5, metadata) if metadata else b"")
                + field_bytes(19, new_inner)
            )
        else:
            inner = decode_fields(first_bytes(fields, 20) or b"")
            old = first_text(inner, 1) or ""
            uid = first_text(inner, 6) or str(uuid.uuid4())
            new_inner = field_text(1, f"{old}\n\n{payload_suffix}" if old else payload_suffix) + field_text(6, uid)
            new_payload = (
                field_varint(1, step_type)
                + field_varint(4, status)
                + (field_bytes(5, metadata) if metadata else b"")
                + field_bytes(20, new_inner)
            )
        self.step_rows[target_idx] = (idx, step_type, status, metadata, new_payload)


def build_antigravity_db_bytes(
    session: CanonicalSession,
    origin: OriginStamp,
    target_session_id: str,
    effective_cwd: str,
    attachments_dir: Path | None = None,
) -> BuiltAntigravityDb:

    """

    Serialize a canonical session into Antigravity 1.5.31 WAL-mode SQLite bytes and sidecar payloads.


    Parameters
    ----------
    session : CanonicalSession
        Window-fitted timeline ready for Antigravity native serialization.
    origin : OriginStamp
        Transfer provenance header stamped onto the initial conversation step.
    target_session_id : str
        Newly allocated UUIDv4 target conversation ID.
    effective_cwd : str
        Normalized target workspace working directory path.
    attachments_dir : Path | None
        Destination brain attachments directory referenced by step attachment markers.


    Returns
    -------
    BuiltAntigravityDb
        Serialized `.db` bytes (`PRAGMA user_version = 1`, WAL mode), trajectory metadata blob,
        step metrics, and staged memories, artifacts, and binary attachments.


    Raises
    ------
    None.

    """

    trajectory_id = str(uuid.uuid4())
    att_dir = attachments_dir or (Path("brain") / target_session_id / "attachments")
    writer = _AgyWriterState(
        target_session_id=target_session_id,
        trajectory_id=trajectory_id,
        origin=origin,
        attachments_dir=att_dir,
    )
    memories: list[MemorySnapshotEvent] = []
    artifacts: list[ArtifactSnapshotEvent] = []
    for ev in session.events:
        writer.emit_event(ev, memories, artifacts)
    writer.flush_trailing_inline()

    meta_blob = _build_trajectory_metadata_blob(
        target_session_id,
        effective_cwd,
        session.started_at,
        git_branch=session.git_branch,
    )
    with tempfile.TemporaryDirectory(prefix="rehitch-agy-build-") as tmp_dir:
        db_file = Path(tmp_dir) / f"{target_session_id}.db"
        with closing(sqlite3.connect(str(db_file), timeout=5)) as conn:
            conn.execute(f"PRAGMA user_version = {CONVERSATION_DB_USER_VERSION}")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(_DDL)
            conn.execute(
                "INSERT INTO trajectory_meta (trajectory_id, cascade_id, trajectory_type, source) "
                "VALUES (?, ?, 4, 17)",
                (trajectory_id, target_session_id),
            )
            conn.execute(
                "INSERT INTO trajectory_metadata_blob (id, data) VALUES ('main', ?)",
                (meta_blob,),
            )
            conn.executemany(
                "INSERT INTO steps (idx, step_type, status, has_subtrajectory, metadata, step_payload, step_format) "
                "VALUES (?, ?, ?, 0, ?, ?, 0)",
                writer.step_rows,
            )
            conn.commit()
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db_bytes = db_file.read_bytes()

    return BuiltAntigravityDb(
        db_bytes=db_bytes,
        trajectory_id=trajectory_id,
        meta_blob=meta_blob,
        step_count=len(writer.step_rows),
        last_user_idx=writer.last_user_idx,
        preview=writer.first_user_preview,
        memories=memories,
        artifacts=artifacts,
        attachments=tuple(writer.staged_attachments),
    )
