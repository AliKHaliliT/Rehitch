import json
import sqlite3
import tempfile
import uuid
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import path_to_file_uri
from rehitch.adapters.harnesses.antigravity.proto_wire import (
    decode_fields,
    field_bytes,
    field_text,
    field_varint,
    first_bytes,
    first_text,
)
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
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
STEP_GENERIC = 132
STATUS_DONE = 3
STATUS_ERROR = 4
PROJECT_ID = "antigravity-cli"

_DDL = """
CREATE TABLE trajectory_meta (
    trajectory_id TEXT PRIMARY KEY,
    cascade_id TEXT NOT NULL,
    trajectory_type INTEGER NOT NULL,
    source INTEGER NOT NULL
);
CREATE TABLE steps (
    idx INTEGER PRIMARY KEY,
    step_type INTEGER NOT NULL,
    status INTEGER NOT NULL,
    has_subtrajectory INTEGER NOT NULL DEFAULT 0,
    metadata BLOB,
    error_details BLOB,
    permissions BLOB,
    task_details BLOB,
    render_info BLOB,
    step_payload BLOB NOT NULL,
    step_format INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_steps_status ON steps(status);
CREATE INDEX idx_steps_step_type ON steps(step_type);
CREATE TABLE gen_metadata (
    idx INTEGER PRIMARY KEY,
    data BLOB NOT NULL
);
CREATE TABLE executor_metadata (
    id TEXT PRIMARY KEY,
    data BLOB NOT NULL
);
CREATE TABLE parent_references (
    id TEXT PRIMARY KEY,
    data BLOB NOT NULL
);
CREATE TABLE trajectory_metadata_blob (
    id TEXT PRIMARY KEY,
    data BLOB NOT NULL
);
CREATE TABLE battle_mode_infos (
    id TEXT PRIMARY KEY,
    data BLOB NOT NULL
);
"""


def _parse_epoch_seconds(timestamp: str | None) -> int:
    if not timestamp:
        return int(datetime.now(UTC).timestamp())
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return int(parsed.timestamp())
    except ValueError:
        return int(datetime.now(UTC).timestamp())


def _build_trajectory_metadata_blob(
    conversation_id: str,
    cwd: str,
    timestamp: str | None,
) -> bytes:
    ws_uri = path_to_file_uri(cwd)
    ts_blob = field_varint(1, _parse_epoch_seconds(timestamp))
    return (
        field_bytes(1, field_text(1, ws_uri))
        + field_bytes(2, ts_blob)
        + field_text(6, conversation_id)
        + field_text(7, ws_uri)
        + field_text(18, PROJECT_ID)
    )


def _step_reference_meta(trajectory_id: str, idx: int, conversation_id: str) -> bytes:
    return field_text(1, trajectory_id) + field_varint(2, idx) + field_text(4, conversation_id)


def _parse_args_dict(arguments_json: str) -> dict[str, object]:
    try:
        parsed = json.loads(arguments_json)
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
    ) -> None:
        self.target_session_id = target_session_id
        self.trajectory_id = trajectory_id
        self.origin_block = format_origin_block(origin, "antigravity")
        self.origin_emitted = False
        self.inline_buffer: list[str] = []
        self.step_rows: list[tuple[int, int, int, bytes | None, bytes]] = []
        self.text_steps: list[tuple[int, int]] = []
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
        full_text = "\n\n".join([*prefix, ev.text]) if prefix else ev.text
        if not self.first_user_preview:
            self.first_user_preview = ev.text[:240]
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
        out_body = f"{tool_meta_header}\n{ev.output_text}" if tool_meta_header else ev.output_text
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
) -> tuple[bytes, int, int, str, list[MemorySnapshotEvent], list[ArtifactSnapshotEvent]]:

    """

    Serialize a canonical session into Antigravity 7-table SQLite bytes with step metadata linkage.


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


    Returns
    -------
    built : tuple[bytes, int, int, str, list[MemorySnapshotEvent], list[ArtifactSnapshotEvent]]
        Raw `.db` file bytes, step count, last user input step index, preview text, memories, artifacts.


    Raises
    ------
    None.

    """

    trajectory_id = str(uuid.uuid4())
    writer = _AgyWriterState(target_session_id=target_session_id, trajectory_id=trajectory_id, origin=origin)
    memories: list[MemorySnapshotEvent] = []
    artifacts: list[ArtifactSnapshotEvent] = []
    for ev in session.events:
        writer.emit_event(ev, memories, artifacts)
    writer.flush_trailing_inline()

    meta_blob = _build_trajectory_metadata_blob(target_session_id, effective_cwd, session.started_at)
    with tempfile.TemporaryDirectory(prefix="rehitch-agy-build-") as tmp_dir:
        db_file = Path(tmp_dir) / f"{target_session_id}.db"
        with closing(sqlite3.connect(str(db_file), timeout=5)) as conn:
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
        db_bytes = db_file.read_bytes()

    return (
        db_bytes,
        len(writer.step_rows),
        writer.last_user_idx,
        writer.first_user_preview,
        memories,
        artifacts,
    )
