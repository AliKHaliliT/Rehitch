import json
import shutil
import sqlite3
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal

from rehitch.adapters.filesystem import file_uri_to_path, read_bounded_jsonl
from rehitch.adapters.harnesses.antigravity.brain_io import read_brain_artifacts
from rehitch.adapters.harnesses.antigravity.knowledge_reader import read_knowledge_memories
from rehitch.adapters.harnesses.antigravity.proto_wire import (
    WIRE_BYTES,
    all_bytes,
    decode_fields,
    first_bytes,
    first_text,
    first_varint,
)
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    ReasoningSummaryEvent,
    SubagentRunEvent,
    SubagentStepSummary,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp, ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.formatting import decode_tool_name, extract_embedded_rehitch_items

STEP_USER_INPUT = 14
STEP_PLANNER_RESPONSE = 15
STEP_GENERIC = 132
STATUS_DONE = 3

CONSERVATIVE_TOOL_STEPS: dict[int, tuple[str, int]] = {
    8: ("view_file", 12),
    9: ("list_directory", 13),
    21: ("run_command", 25),
    38: ("mcp_tool", 42),
    86: ("file_change", 90),
    112: ("shell_exec", 116),
}


def _copy_sqlite_snapshot(db_path: Path, max_source_bytes: int) -> tuple[Path, Path, str]:
    if db_path.is_symlink():
        raise CorruptSessionError(f"Refusing symlinked Antigravity SQLite DB: {db_path}")
    if not db_path.is_file():
        raise CorruptSessionError(f"Missing Antigravity SQLite DB: {db_path}")
    if db_path.stat().st_size > max_source_bytes:
        raise CorruptSessionError(f"Antigravity SQLite DB exceeds size limit: {db_path}")

    tmp_dir = Path(tempfile.mkdtemp(prefix="rehitch-agy-read-"))
    copied_db = tmp_dir / db_path.name
    shutil.copyfile(db_path, copied_db)
    for suffix in ("-wal", "-shm"):
        sidecar = db_path.with_name(db_path.name + suffix)
        if sidecar.is_symlink():
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise CorruptSessionError(f"Refusing symlinked SQLite sidecar: {sidecar}")
        if sidecar.is_file():
            shutil.copyfile(sidecar, copied_db.with_name(copied_db.name + suffix))

    snapshot_path = tmp_dir / "clean_snapshot.db"
    src_conn: sqlite3.Connection | None = None
    dst_conn: sqlite3.Connection | None = None
    try:
        src_conn = sqlite3.connect(str(copied_db), timeout=5)
        dst_conn = sqlite3.connect(str(snapshot_path), timeout=5)
        src_conn.backup(dst_conn)
    except sqlite3.Error as exc:
        raise CorruptSessionError(f"Unreadable Antigravity SQLite DB: {db_path}") from exc
    finally:
        if dst_conn is not None:
            dst_conn.close()
        if src_conn is not None:
            src_conn.close()

    digest = sha256(snapshot_path.read_bytes()).hexdigest()
    return tmp_dir, snapshot_path, digest


def _decode_trajectory_metadata(blob: bytes | None) -> tuple[str | None, str | None]:
    if not blob:
        return None, None
    try:
        fields = decode_fields(blob)
    except CorruptSessionError:
        return None, None
    cwd: str | None = None
    ws_blob = first_bytes(fields, 1)
    if ws_blob:
        ws_uri = first_text(decode_fields(ws_blob), 1)
        if ws_uri:
            cwd = file_uri_to_path(ws_uri)
    if cwd is None:
        raw_uri = first_text(fields, 7)
        if raw_uri:
            cwd = file_uri_to_path(raw_uri)

    started_at: str | None = None
    ts_blob = first_bytes(fields, 2)
    if ts_blob:
        seconds = first_varint(decode_fields(ts_blob), 1)
        if seconds is not None:
            started_at = datetime.fromtimestamp(seconds, tz=UTC).isoformat().replace("+00:00", "Z")
    return cwd, started_at


def _read_sqlite_payload(
    db_path: Path,
    antigravity_cli_home: Path,
    max_source_bytes: int,
    max_records: int,
) -> tuple[str, str | None, str | None, str | None, list[tuple[int, int, int, bytes | None, bytes]], list[SubagentRunEvent], str]:
    tmp_dir, snapshot_path, digest = _copy_sqlite_snapshot(db_path, max_source_bytes)
    try:
        with closing(sqlite3.connect(str(snapshot_path), timeout=5)) as conn:
            traj_rows = conn.execute(
                "SELECT trajectory_id, cascade_id, trajectory_type, source FROM trajectory_meta"
            ).fetchall()
            if not traj_rows:
                raise CorruptSessionError(f"Antigravity DB missing trajectory_meta: {db_path}")
            main_rows = [r for r in traj_rows if r[2] == 4 and r[3] == 17]
            chosen = main_rows[0] if main_rows else traj_rows[0]
            session_id = str(chosen[1])
            meta_row = conn.execute(
                "SELECT data FROM trajectory_metadata_blob WHERE id = 'main'"
            ).fetchone()
            cwd, started_at = _decode_trajectory_metadata(meta_row[0] if meta_row else None)
            step_rows = conn.execute(
                "SELECT idx, step_type, status, metadata, step_payload FROM steps ORDER BY idx ASC"
            ).fetchall()
            if len(step_rows) > max_records:
                raise CorruptSessionError(f"Antigravity DB step count exceeds limit: {db_path}")
    except sqlite3.Error as exc:
        raise CorruptSessionError(f"Invalid Antigravity DB schema in {db_path}") from exc
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    title, child_runs = _read_summary_metadata(antigravity_cli_home, session_id)
    steps = [
        (
            int(r[0]),
            int(r[1]),
            int(r[2]),
            bytes(r[3]) if r[3] is not None else None,
            bytes(r[4]),
        )
        for r in step_rows
    ]
    return session_id, cwd, started_at, title, steps, child_runs, digest


def _read_summary_metadata(
    antigravity_cli_home: Path,
    session_id: str,
) -> tuple[str | None, list[SubagentRunEvent]]:
    summary_db = antigravity_cli_home / "conversation_summaries.db"
    if not summary_db.is_file() or summary_db.is_symlink():
        return None, []
    title: str | None = None
    children: list[SubagentRunEvent] = []
    try:
        tmp_dir, clean_summary, _ = _copy_sqlite_snapshot(summary_db, 67_108_864)
    except CorruptSessionError:
        return None, []
    try:
        with closing(sqlite3.connect(str(clean_summary), timeout=5)) as conn:
            row = conn.execute(
                "SELECT title FROM conversation_summaries WHERE conversation_id = ?",
                (session_id,),
            ).fetchone()
            if row and isinstance(row[0], str) and row[0].strip():
                title = row[0].strip()
            child_rows = conn.execute(
                "SELECT conversation_id, title, preview, agent_name, status, last_modified_time "
                "FROM conversation_summaries WHERE parent_conversation_id = ? "
                "ORDER BY last_modified_time ASC",
                (session_id,),
            ).fetchall()
            for idx, crow in enumerate(child_rows):
                cid = str(crow[0])
                status_raw = str(crow[4] or "").lower()
                st: Literal["completed", "failed", "killed"] = (
                    "failed" if "fail" in status_raw else "killed" if "kill" in status_raw else "completed"
                )
                children.append(
                    SubagentRunEvent(
                        subagent_id=cid,
                        role_or_name=str(crow[3] or crow[1] or "subagent"),
                        prompt=str(crow[1] or cid),
                        status=st,
                        final_output=str(crow[2] or ""),
                        timestamp=str(crow[5]) if isinstance(crow[5], str) and crow[5] else None,
                        turn_index=0,
                        provenance=ProvenanceRef(
                            source_harness="antigravity",
                            source_session_id=session_id,
                            record_index=idx,
                            native_record_type="conversation_summary_child",
                            native_id=cid,
                        ),
                    )
                )
    except sqlite3.Error:
        return title, []
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return title, children


def _decode_tool_call_proto(
    raw_call: bytes,
) -> tuple[str, HarnessId, str, str]:
    call_fields = decode_fields(raw_call)
    call_id = first_text(call_fields, 1) or "call-unknown"
    raw_name = first_text(call_fields, 2) or "unknown_tool"
    args_json = first_text(call_fields, 3) or "{}"
    src_harness, decoded_tool, _ = decode_tool_name(raw_name, "antigravity")
    return call_id, src_harness, decoded_tool, args_json


class _AgyParseState:
    def __init__(self, session_id: str, subagents: list[SubagentRunEvent]) -> None:
        self.session_id = session_id
        self.subagents_by_id = {run.subagent_id: run for run in subagents}
        self.consumed_subagents: set[str] = set()
        self.origins: list[OriginStamp] = []
        self.events: list[TimelineEvent] = []
        self.pending_calls: list[tuple[str, HarnessId, str, str, int, int]] = []
        self.turn_index = -1

    def handle_text_with_embedded(self, raw_text: str, turn_idx: int) -> str:
        origins, embedded, cleaned = extract_embedded_rehitch_items(raw_text)
        for stamp in origins:
            if stamp not in self.origins:
                self.origins.append(stamp)
        for ev in embedded:
            self.events.append(ev.model_copy(update={"turn_index": turn_idx}))
            if isinstance(ev, SubagentRunEvent):
                self.consumed_subagents.add(ev.subagent_id)
        return cleaned

    def handle_user_step(self, step_idx: int, fields: tuple[object, ...]) -> None:
        from rehitch.adapters.harnesses.antigravity.proto_wire import ProtoField

        proto_fields = tuple(f for f in fields if isinstance(f, ProtoField))
        nested_bytes = first_bytes(proto_fields, 19)
        if not nested_bytes:
            return
        nested = decode_fields(nested_bytes)
        raw_text = first_text(nested, 2) or first_text(nested, 1) or ""
        next_turn = max(0, self.turn_index + 1)
        cleaned = self.handle_text_with_embedded(raw_text, next_turn)
        self.turn_index = next_turn
        self.events.append(
            UserMessageEvent(
                text=cleaned,
                turn_index=next_turn,
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=self.session_id,
                    record_index=step_idx,
                    native_record_type="user_input",
                ),
            )
        )

    def handle_planner_step(self, step_idx: int, fields: tuple[object, ...]) -> None:
        from rehitch.adapters.harnesses.antigravity.proto_wire import ProtoField

        proto_fields = tuple(f for f in fields if isinstance(f, ProtoField))
        nested_bytes = first_bytes(proto_fields, 20)
        if not nested_bytes:
            return
        nested = decode_fields(nested_bytes)
        turn_idx = max(0, self.turn_index)

        has_opaque = any(all_bytes(nested, fnum) for fnum in (3, 8, 9))
        if has_opaque:
            self.events.append(
                ReasoningSummaryEvent(
                    summary_text="",
                    opaque_signature_omitted=True,
                    turn_index=turn_idx,
                    provenance=ProvenanceRef(
                        source_harness="antigravity",
                        source_session_id=self.session_id,
                        record_index=step_idx,
                        native_record_type="planner_thought_signature",
                    ),
                )
            )

        raw_text = first_text(nested, 1) or ""
        cleaned = self.handle_text_with_embedded(raw_text, turn_idx)
        if cleaned:
            self.events.append(
                AssistantMessageEvent(
                    text=cleaned,
                    turn_index=turn_idx,
                    provenance=ProvenanceRef(
                        source_harness="antigravity",
                        source_session_id=self.session_id,
                        record_index=step_idx,
                        native_record_type="planner_response",
                    ),
                )
            )

        for block_idx, raw_call in enumerate(all_bytes(nested, 7)):
            call_id, src_h, decoded_tool, args_json = _decode_tool_call_proto(raw_call)
            self.pending_calls.append((call_id, src_h, decoded_tool, args_json, step_idx, block_idx))

    def _pop_pending_call(self, target_call_id: str | None) -> tuple[str, HarnessId, str, str] | None:
        if not self.pending_calls:
            return None
        if target_call_id:
            for pos, entry in enumerate(self.pending_calls):
                if entry[0] == target_call_id:
                    self.pending_calls.pop(pos)
                    return entry[0], entry[1], entry[2], entry[3]
        entry = self.pending_calls.pop(0)
        return entry[0], entry[1], entry[2], entry[3]

    def handle_generic_step(
        self,
        step_idx: int,
        status: int,
        metadata: bytes | None,
        fields: tuple[object, ...],
    ) -> None:
        from rehitch.adapters.harnesses.antigravity.proto_wire import ProtoField

        proto_fields = tuple(f for f in fields if isinstance(f, ProtoField))
        nested_bytes = first_bytes(proto_fields, 140)
        meta_bytes = metadata or first_bytes(proto_fields, 5)
        call_from_meta: tuple[str, HarnessId, str, str] | None = None
        if meta_bytes:
            native_call = first_bytes(decode_fields(meta_bytes), 4)
            if native_call:
                call_from_meta = _decode_tool_call_proto(native_call)

        nested = decode_fields(nested_bytes) if nested_bytes else ()
        res_bytes = first_bytes(nested, 2)
        res_fields = decode_fields(res_bytes) if res_bytes else ()
        raw_out = first_text(res_fields, 1) or ""

        meta_call_id = call_from_meta[0] if call_from_meta else None
        if meta_call_id is None:
            for kv_raw in all_bytes(res_fields, 2):
                kv_fields = decode_fields(kv_raw)
                key = first_text(kv_fields, 1)
                val = first_text(kv_fields, 2)
                if key in {"rehitch_call_id", "session_migrate_call_id"} and val:
                    meta_call_id = val

        matched = self._pop_pending_call(meta_call_id)
        chosen = matched or call_from_meta or (meta_call_id or f"agy-step-{step_idx}", "antigravity", "generic_tool", "{}")
        call_id, src_h, tool_name, args_json = chosen

        args_dict: dict[str, object] = {}
        for kv_raw in all_bytes(nested, 1):
            kv_fields = decode_fields(kv_raw)
            k = first_text(kv_fields, 1)
            v = first_text(kv_fields, 2)
            if k is not None and v is not None:
                try:
                    args_dict[k] = json.loads(v)
                except json.JSONDecodeError:
                    args_dict[k] = v
        if args_dict and args_json == "{}":
            args_json = json.dumps(args_dict, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

        dec_src, dec_name, clean_out = decode_tool_name(tool_name, "antigravity", raw_out)
        final_src = src_h if src_h != "antigravity" else dec_src
        self.events.append(
            ToolExchangeEvent(
                call_id=call_id,
                tool_name=dec_name,
                source_harness=final_src,
                arguments_json=args_json,
                output_text=clean_out,
                is_error=(status != STATUS_DONE),
                turn_index=max(0, self.turn_index),
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=self.session_id,
                    record_index=step_idx,
                    native_record_type="generic_tool",
                    native_id=call_id,
                ),
            )
        )

    def handle_conservative_step(
        self,
        step_idx: int,
        step_type: int,
        status: int,
        fields: tuple[object, ...],
    ) -> None:
        from rehitch.adapters.harnesses.antigravity.proto_wire import ProtoField

        proto_fields = tuple(f for f in fields if isinstance(f, ProtoField))
        tool_label, expected_fnum = CONSERVATIVE_TOOL_STEPS[step_type]
        sub_bytes = first_bytes(proto_fields, expected_fnum)
        if sub_bytes is None:
            for field in proto_fields:
                if field.field_number not in {1, 4, 5} and field.wire_type == WIRE_BYTES and isinstance(field.value, bytes):
                    sub_bytes = field.value
                    break
        sub_fields = decode_fields(sub_bytes) if sub_bytes else proto_fields
        strings: dict[str, str] = {}
        for f in sub_fields:
            if f.wire_type == WIRE_BYTES and isinstance(f.value, bytes):
                try:
                    text_val = f.value.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                if text_val.strip():
                    strings[f"f{f.field_number}"] = text_val

        tool_name = strings.get("f2") if step_type == 38 and "f2" in strings else tool_label
        out_text = strings.get("f8") or strings.get("f3") or strings.get("f2") or ""
        args_payload = {k: v for k, v in strings.items() if k not in {"f8", "f3"}}
        self.events.append(
            ToolExchangeEvent(
                call_id=f"agy-{tool_label}-{step_idx}",
                tool_name=tool_name or tool_label,
                source_harness="antigravity",
                arguments_json=json.dumps(args_payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
                output_text=out_text,
                is_error=(status != STATUS_DONE),
                turn_index=max(0, self.turn_index),
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=self.session_id,
                    record_index=step_idx,
                    native_record_type=tool_label,
                ),
            )
        )

    def finalize_unmatched_and_subagents(self) -> None:
        for call_id, src_h, tool_name, args_json, step_idx, block_idx in self.pending_calls:
            self.events.append(
                ToolExchangeEvent(
                    call_id=call_id,
                    tool_name=tool_name,
                    source_harness=src_h,
                    arguments_json=args_json,
                    output_text="",
                    is_error=True,
                    turn_index=max(0, self.turn_index),
                    provenance=ProvenanceRef(
                        source_harness="antigravity",
                        source_session_id=self.session_id,
                        record_index=step_idx,
                        block_index=block_idx,
                        native_record_type="incomplete_tool_call",
                        native_id=call_id,
                    ),
                )
            )
        for sub_id, run in self.subagents_by_id.items():
            if sub_id not in self.consumed_subagents:
                self.events.append(run.model_copy(update={"turn_index": max(0, self.turn_index)}))


class _JetskiParser:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.cwd: str | None = None
        self.started_at: str | None = None
        self.updated_at: str | None = None
        self.events: list[TimelineEvent] = []
        self.origins: list[OriginStamp] = []
        self.turn_idx = -1

    def _absorb_embedded(self, text: str, turn_idx: int) -> str:
        orgs, embedded, cleaned = extract_embedded_rehitch_items(text)
        for stamp in orgs:
            if stamp not in self.origins:
                self.origins.append(stamp)
        self.events.extend(ev.model_copy(update={"turn_index": turn_idx}) for ev in embedded)
        return cleaned

    def handle_record(self, idx: int, rec: Mapping[str, object]) -> None:
        if isinstance(rec.get("cwd"), str):
            self.cwd = str(rec["cwd"])
        ts = str(rec["timestamp"]) if isinstance(rec.get("timestamp"), str) else None
        if ts:
            self.started_at = self.started_at or ts
            self.updated_at = ts

        role = str(rec.get("role") or rec.get("type") or "").lower()
        text = str(rec.get("text") or rec.get("content") or "")
        if role in {"user", "human"}:
            self.turn_idx = max(0, self.turn_idx + 1)
            cleaned = self._absorb_embedded(text, self.turn_idx)
            self.events.append(
                UserMessageEvent(
                    text=cleaned,
                    timestamp=ts,
                    turn_index=self.turn_idx,
                    provenance=ProvenanceRef(
                        source_harness="antigravity",
                        source_session_id=self.session_id,
                        record_index=idx,
                        native_record_type="jetski_user",
                    ),
                )
            )
        elif role in {"assistant", "model"}:
            cleaned = self._absorb_embedded(text, max(0, self.turn_idx))
            if cleaned:
                self.events.append(
                    AssistantMessageEvent(
                        text=cleaned,
                        model=str(rec.get("model")) if isinstance(rec.get("model"), str) else None,
                        timestamp=ts,
                        turn_index=max(0, self.turn_idx),
                        provenance=ProvenanceRef(
                            source_harness="antigravity",
                            source_session_id=self.session_id,
                            record_index=idx,
                            native_record_type="jetski_assistant",
                        ),
                    )
                )
        elif role in {"tool", "tool_exchange"}:
            self.events.append(
                ToolExchangeEvent(
                    call_id=str(rec.get("call_id") or f"jetski-call-{idx}"),
                    tool_name=str(rec.get("tool_name") or "tool"),
                    source_harness="antigravity",
                    arguments_json=json.dumps(
                        rec.get("arguments") or {}, ensure_ascii=False, separators=(",", ":")
                    ),
                    output_text=str(rec.get("output") or text),
                    is_error=bool(rec.get("is_error", False)),
                    turn_index=max(0, self.turn_idx),
                    provenance=ProvenanceRef(
                        source_harness="antigravity",
                        source_session_id=self.session_id,
                        record_index=idx,
                        native_record_type="jetski_tool",
                    ),
                )
            )
        elif role in {"subagent", "invoke_subagent"}:
            raw_steps = rec.get("tool_steps")
            step_list = raw_steps if isinstance(raw_steps, list) else []
            step_objs = tuple(
                SubagentStepSummary(
                    tool_name=str(s.get("tool_name") or "step"),
                    arguments_preview=str(s.get("arguments_preview") or ""),
                    output_preview=str(s.get("output_preview") or ""),
                    is_error=bool(s.get("is_error", False)),
                )
                for s in step_list
                if isinstance(s, Mapping)
            )
            self.events.append(
                SubagentRunEvent(
                    subagent_id=str(rec.get("subagent_id") or f"jetski-sub-{idx}"),
                    role_or_name=str(rec.get("role_or_name") or "subagent"),
                    model=str(rec.get("model")) if isinstance(rec.get("model"), str) else None,
                    prompt=str(rec.get("prompt") or text),
                    status="completed",
                    tool_steps=step_objs,
                    final_output=str(rec.get("final_output") or ""),
                    turn_index=max(0, self.turn_idx),
                    provenance=ProvenanceRef(
                        source_harness="antigravity",
                        source_session_id=self.session_id,
                        record_index=idx,
                        native_record_type="jetski_subagent",
                    ),
                )
            )


def _read_jetski_transcript(
    transcript_path: Path,
    antigravity_home: Path,
    max_source_bytes: int,
    max_record_bytes: int,
    max_records: int,
) -> CanonicalSession:
    records, sha_hex = read_bounded_jsonl(
        transcript_path,
        max_source_bytes=max_source_bytes,
        max_record_bytes=max_record_bytes,
        max_records=max_records,
    )
    if not records:
        raise CorruptSessionError(f"Empty Jetski transcript: {transcript_path}")

    session_id = transcript_path.parent.parent.parent.name
    parser = _JetskiParser(session_id)
    for idx, rec in enumerate(records):
        parser.handle_record(idx, rec)

    all_events = _merge_sidecar_events(
        parser.events, parser.origins, antigravity_home, parser.cwd, session_id
    )
    return CanonicalSession(
        session_id=session_id,
        source_harness="antigravity",
        source_path=str(transcript_path),
        source_sha256=sha_hex,
        cwd=parser.cwd,
        started_at=parser.started_at,
        updated_at=parser.updated_at,
        origin_chain=tuple(parser.origins),
        events=all_events,
        raw_record_count=len(records),
    )


def _merge_sidecar_events(
    events: Sequence[TimelineEvent],
    origins: Sequence[OriginStamp],
    antigravity_home: Path,
    cwd: str | None,
    session_id: str,
) -> tuple[TimelineEvent, ...]:
    existing_mem = {(ev.scope, ev.title) for ev in events if isinstance(ev, MemorySnapshotEvent)}
    sidecar_memories = (
        []
        if origins
        else [
            mem
            for mem in read_knowledge_memories(antigravity_home, cwd, session_id)
            if (mem.scope, mem.title) not in existing_mem
        ]
    )

    existing_art_kinds = {ev.artifact_kind for ev in events if isinstance(ev, ArtifactSnapshotEvent)}
    if "todo_list" in existing_art_kinds or "task_checklist" in existing_art_kinds:
        existing_art_kinds = existing_art_kinds | {"todo_list", "task_checklist"}
    existing_art_keys = {
        (ev.artifact_kind, ev.source_relpath)
        for ev in events
        if isinstance(ev, ArtifactSnapshotEvent)
    }
    sidecar_artifacts = [
        art
        for art in read_brain_artifacts(antigravity_home, session_id)
        if (art.artifact_kind, art.source_relpath) not in existing_art_keys
        and (not origins or art.artifact_kind not in existing_art_kinds)
    ]
    return (*sidecar_memories, *sidecar_artifacts, *events)


def read_antigravity_session(
    session_path: Path,
    antigravity_cli_home: Path,
    antigravity_home: Path,
    max_source_bytes: int,
    max_record_bytes: int,
    max_records: int,
) -> CanonicalSession:

    """

    Parse a Google Antigravity CLI `.db` trajectory or Jetski `transcript.jsonl` into canonical events.


    Parameters
    ----------
    session_path : Path
        Path to `<antigravity_cli_home>/conversations/<uuid>.db` or Jetski `transcript.jsonl`.
    antigravity_cli_home : Path
        Antigravity CLI root housing `conversations/` and `conversation_summaries.db`.
    antigravity_home : Path
        Antigravity app root housing `brain/` and `knowledge/`.
    max_source_bytes : int
        Maximum permitted database or transcript file byte limit.
    max_record_bytes : int
        Maximum permitted JSONL line byte limit for Jetski transcripts.
    max_records : int
        Maximum permitted step or record count.


    Returns
    -------
    session : CanonicalSession
        Complete parsed canonical timeline with provenance, tools, artifacts, and memories.


    Raises
    ------
    CorruptSessionError
        When the SQLite database or protobuf wire payloads are malformed or empty.

    """

    if session_path.suffix != ".db":
        return _read_jetski_transcript(
            session_path,
            antigravity_home,
            max_source_bytes,
            max_record_bytes,
            max_records,
        )

    session_id, cwd, started_at, title, steps, child_runs, digest = _read_sqlite_payload(
        session_path, antigravity_cli_home, max_source_bytes, max_records
    )
    if not steps:
        raise CorruptSessionError(f"Empty Antigravity step table in {session_path}")

    state = _AgyParseState(session_id=session_id, subagents=child_runs)
    for step_idx, step_type, status, metadata, payload in steps:
        fields = decode_fields(payload)
        if step_type == STEP_USER_INPUT:
            state.handle_user_step(step_idx, fields)
        elif step_type == STEP_PLANNER_RESPONSE:
            state.handle_planner_step(step_idx, fields)
        elif step_type == STEP_GENERIC:
            state.handle_generic_step(step_idx, status, metadata, fields)
        elif step_type in CONSERVATIVE_TOOL_STEPS:
            state.handle_conservative_step(step_idx, step_type, status, fields)

    state.finalize_unmatched_and_subagents()
    all_events = _merge_sidecar_events(state.events, state.origins, antigravity_home, cwd, session_id)
    return CanonicalSession(
        session_id=session_id,
        source_harness="antigravity",
        source_path=str(session_path),
        source_sha256=digest,
        cwd=cwd,
        title=title,
        started_at=started_at,
        updated_at=started_at,
        cli_version="1.4.12",
        origin_chain=tuple(state.origins),
        events=all_events,
        raw_record_count=len(steps),
    )
