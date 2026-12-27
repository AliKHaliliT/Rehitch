import json
import shutil
import sqlite3
import tempfile
from collections.abc import Mapping, Sequence
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal, cast

from rehitch.adapters.filesystem import file_uri_to_path, read_bounded_jsonl
from rehitch.adapters.harnesses.antigravity.brain_io import (
    extract_antigravity_attachments,
    find_brain_dirs,
    read_brain_artifacts,
    read_step_media,
)
from rehitch.adapters.harnesses.antigravity.knowledge_reader import read_knowledge_memories
from rehitch.adapters.harnesses.antigravity.proto_wire import (
    WIRE_BYTES,
    ProtoField,
    all_bytes,
    decode_fields,
    first_bytes,
    first_text,
    first_varint,
)
from rehitch.core.json_text import load_json
from rehitch.core.logging import get_package_logger
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    ReasoningSummaryEvent,
    StateSwitchEvent,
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

logger = get_package_logger("adapters.harnesses")

STEP_USER_INPUT = 14
STEP_PLANNER_RESPONSE = 15
STEP_CHECKPOINT = 23
STEP_GENERIC = 132
STATUS_DONE = 3

CHILD_CONVERSATION_RECORD = "conversation_summary_child"

CONSERVATIVE_TOOL_STEPS: dict[int, tuple[str, int]] = {
    8: ("view_file", 12),
    9: ("list_directory", 13),
    21: ("run_command", 25),
    38: ("mcp_tool", 42),
    86: ("file_change", 90),
    112: ("shell_exec", 116),
}

_VALID_SUBAGENT_STATUSES = frozenset({"completed", "failed", "killed", "interrupted"})


def _normalize_iso_timestamp(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip()
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except ValueError:
        return cleaned


def _parse_ts_epoch(raw: str | None) -> float | None:
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.timestamp()
    except ValueError:
        return None


def _has_post_transfer_activity(
    events: Sequence[TimelineEvent],
    origins: Sequence[OriginStamp],
    updated_at: str | None,
) -> bool:
    if not origins:
        return True
    last_hop_ts = _parse_ts_epoch(origins[-1].transferred_at)
    if last_hop_ts is None:
        return False
    for ev in events:
        ev_ts = _parse_ts_epoch(ev.timestamp)
        if ev_ts is not None and ev_ts > last_hop_ts + 1.0:
            return True
    upd_ts = _parse_ts_epoch(updated_at)
    return upd_ts is not None and upd_ts > last_hop_ts + 1.0


def _copy_sqlite_snapshot(db_path: Path, max_source_bytes: int) -> tuple[Path, Path, str]:
    if db_path.is_symlink():
        raise CorruptSessionError(f"Refusing symlinked Antigravity SQLite DB: {db_path}")
    if not db_path.is_file():
        raise CorruptSessionError(f"Missing Antigravity SQLite DB: {db_path}")

    total_size = db_path.stat().st_size
    for suffix in ("-wal", "-shm"):
        sidecar = db_path.with_name(db_path.name + suffix)
        if sidecar.is_symlink():
            raise CorruptSessionError(f"Refusing symlinked SQLite sidecar: {sidecar}")
        if sidecar.is_file() and suffix == "-wal":
            total_size += sidecar.stat().st_size
    if total_size > max_source_bytes:
        raise CorruptSessionError(f"Antigravity SQLite DB exceeds size limit: {db_path}")

    tmp_dir = Path(tempfile.mkdtemp(prefix="rehitch-agy-read-"))
    snapshot_path = tmp_dir / "clean_snapshot.db"
    ro_uri = f"{db_path.resolve().as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(ro_uri, uri=True, timeout=5)) as src_conn:
            with closing(sqlite3.connect(str(snapshot_path), timeout=5)) as dst_conn:
                src_conn.backup(dst_conn)
        digest = sha256(snapshot_path.read_bytes()).hexdigest()
        return tmp_dir, snapshot_path, digest
    except sqlite3.Error as exc:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise CorruptSessionError(f"Unreadable Antigravity SQLite DB: {db_path}") from exc
    except BaseException:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def _open_sqlite_snapshot(snapshot: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(snapshot), timeout=5)
    # Rehitch reads tables alone, so SQLite refuses a view that stands in for one instead of running it.
    conn.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_VIEW, False)
    return conn


def _decode_metadata_cwd(fields: tuple[ProtoField, ...]) -> str | None:
    ws_blob = first_bytes(fields, 1)
    if ws_blob:
        try:
            ws_uri = first_text(decode_fields(ws_blob), 1)
            if ws_uri:
                return file_uri_to_path(ws_uri)
        except CorruptSessionError:
            pass
    raw_uri = first_text(fields, 7)
    return file_uri_to_path(raw_uri) if raw_uri else None


def _decode_metadata_ts(fields: tuple[ProtoField, ...]) -> str | None:
    ts_blob = first_bytes(fields, 2)
    if not ts_blob:
        return None
    try:
        seconds = first_varint(decode_fields(ts_blob), 1)
        if seconds is not None:
            return datetime.fromtimestamp(seconds, tz=UTC).isoformat().replace("+00:00", "Z")
    except (CorruptSessionError, OverflowError, OSError, ValueError):
        return None
    return None


def _decode_trajectory_metadata(blob: bytes | None) -> tuple[str | None, str | None]:
    if not blob:
        return None, None
    try:
        fields = decode_fields(blob)
    except CorruptSessionError:
        return None, None
    return _decode_metadata_cwd(fields), _decode_metadata_ts(fields)


def _decode_trajectory_git_branch(blob: bytes | None) -> str | None:
    if not blob:
        return None
    try:
        ws_blob = first_bytes(decode_fields(blob), 1)
        if not ws_blob:
            return None
        branch = first_text(decode_fields(ws_blob), 4)
        return branch.strip() if branch and branch.strip() else None
    except CorruptSessionError:
        return None


def _read_child_db_details(
    antigravity_cli_home: Path,
    child_id: str,
    max_source_bytes: int,
    max_records: int,
) -> tuple[str | None, tuple[SubagentStepSummary, ...], str | None]:
    child_db = antigravity_cli_home / "conversations" / f"{child_id}.db"
    if not child_db.is_file() or child_db.is_symlink():
        return None, (), None
    try:
        child_session = _read_antigravity_db(
            session_path=child_db,
            antigravity_cli_home=antigravity_cli_home,
            antigravity_home=antigravity_cli_home.parent / "antigravity",
            max_source_bytes=max_source_bytes,
            max_records=max_records,
            include_children=False,
        )
    except CorruptSessionError as exc:
        logger.warning("Kept only the summary of unreadable child conversation %s: %s", child_db, exc)
        return None, (), None
    prompt = next((ev.text for ev in child_session.events if isinstance(ev, UserMessageEvent)), None)
    final_out = next(
        (ev.text for ev in reversed(child_session.events) if isinstance(ev, AssistantMessageEvent)),
        None,
    )
    steps = tuple(
        SubagentStepSummary(
            tool_name=ev.tool_name,
            arguments_preview=ev.arguments_json[:160],
            output_preview=ev.output_text[:160],
            is_error=ev.is_error,
        )
        for ev in child_session.events
        if isinstance(ev, ToolExchangeEvent)
    )
    return prompt, steps, final_out


def _map_subagent_status(status_raw: str) -> Literal["completed", "failed", "killed", "interrupted"]:
    lowered = status_raw.lower()
    if "fail" in lowered or "error" in lowered:
        return "failed"
    if "kill" in lowered or "cancel" in lowered:
        return "killed"
    if "interrupt" in lowered or "running" in lowered or "pending" in lowered:
        return "interrupted"
    return "completed"


def _read_summary_metadata(
    antigravity_cli_home: Path,
    session_id: str,
    max_source_bytes: int = 67_108_864,
    max_records: int = 100_000,
    include_children: bool = True,
) -> tuple[str | None, str | None, list[SubagentRunEvent]]:
    summary_db = antigravity_cli_home / "conversation_summaries.db"
    if not summary_db.is_file() or summary_db.is_symlink():
        return None, None, []
    title: str | None = None
    updated_at: str | None = None
    children: list[SubagentRunEvent] = []
    try:
        tmp_dir, clean_summary, _ = _copy_sqlite_snapshot(summary_db, 67_108_864)
    except CorruptSessionError as exc:
        logger.warning("Left out all child conversations in unreadable %s: %s", summary_db, exc)
        return None, None, []
    try:
        with closing(_open_sqlite_snapshot(clean_summary)) as conn:
            row = conn.execute(
                "SELECT title, last_modified_time FROM conversation_summaries WHERE conversation_id = ?",
                (session_id,),
            ).fetchone()
            if row:
                if isinstance(row[0], str) and row[0].strip():
                    title = row[0].strip()
                if isinstance(row[1], str) and row[1].strip():
                    updated_at = _normalize_iso_timestamp(row[1])
            if not include_children:
                return title, updated_at, []
            child_rows = conn.execute(
                "SELECT conversation_id, title, preview, agent_name, status, last_modified_time "
                "FROM conversation_summaries WHERE parent_conversation_id = ? "
                "ORDER BY last_modified_time ASC",
                (session_id,),
            ).fetchall()
    except sqlite3.Error as exc:
        # The message of this error can quote a stored title, so only its kind is logged.
        logger.warning("Left out all child conversations in %s: %s", summary_db, type(exc).__name__)
        return title, updated_at, []
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    for idx, crow in enumerate(child_rows):
        cid = str(crow[0])
        child_prompt, child_steps, child_final = _read_child_db_details(
            antigravity_cli_home, cid, max_source_bytes, max_records
        )
        children.append(
            SubagentRunEvent(
                subagent_id=cid,
                role_or_name=str(crow[3] or crow[1] or "subagent"),
                prompt=child_prompt or str(crow[1] or cid),
                status=_map_subagent_status(str(crow[4] or "")),
                tool_steps=child_steps,
                final_output=child_final if child_final is not None else str(crow[2] or ""),
                timestamp=_normalize_iso_timestamp(str(crow[5])) if isinstance(crow[5], str) and crow[5] else None,
                turn_index=0,
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=session_id,
                    record_index=idx,
                    native_record_type=CHILD_CONVERSATION_RECORD,
                    native_id=cid,
                ),
            )
        )
    return title, updated_at, children


def _read_steps(
    conn: sqlite3.Connection,
    db_path: Path,
    max_source_bytes: int,
    max_records: int,
) -> list[tuple[int, int, int, bytes | None, bytes]]:
    (step_count,) = conn.execute("SELECT COUNT(*) FROM steps").fetchone()
    if step_count > max_records:
        raise CorruptSessionError(f"Antigravity DB step count exceeds limit: {db_path}")
    steps: list[tuple[int, int, int, bytes | None, bytes]] = []
    used_bytes = 0
    for idx, step_type, status, metadata, payload in conn.execute(
        "SELECT idx, step_type, status, metadata, step_payload FROM steps ORDER BY idx ASC"
    ):
        if not isinstance(payload, bytes) or not isinstance(metadata, bytes | None):
            raise CorruptSessionError(f"Antigravity DB step {idx} is not stored as bytes: {db_path}")
        if not isinstance(step_type, int) or not isinstance(status, int):
            raise CorruptSessionError(f"Antigravity DB step {idx} has no numeric type and status: {db_path}")
        # The file holds a column default once and returns it for many rows, so its size does not bound theirs.
        used_bytes += len(payload) + len(metadata or b"")
        if used_bytes > max_source_bytes:
            raise CorruptSessionError(f"Antigravity DB steps exceed the size limit: {db_path}")
        steps.append((int(idx), step_type, status, metadata, payload))
    return steps


def _read_sqlite_payload(
    db_path: Path,
    antigravity_cli_home: Path,
    max_source_bytes: int,
    max_records: int,
    include_children: bool = True,
) -> tuple[
    str,
    str | None,
    str | None,
    str | None,
    str | None,
    str | None,
    list[tuple[int, int, int, bytes | None, bytes]],
    list[SubagentRunEvent],
    str,
]:
    tmp_dir, snapshot_path, digest = _copy_sqlite_snapshot(db_path, max_source_bytes)
    try:
        with closing(_open_sqlite_snapshot(snapshot_path)) as conn:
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
            meta_blob = meta_row[0] if meta_row else None
            cwd, started_at = _decode_trajectory_metadata(meta_blob)
            git_branch = _decode_trajectory_git_branch(meta_blob)
            steps = _read_steps(conn, db_path, max_source_bytes, max_records)
    except sqlite3.Error as exc:
        raise CorruptSessionError(f"Invalid Antigravity DB schema in {db_path}") from exc
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    title, updated_at, child_runs = _read_summary_metadata(
        antigravity_cli_home,
        session_id,
        max_source_bytes=max_source_bytes,
        max_records=max_records,
        include_children=include_children,
    )
    return session_id, cwd, git_branch, started_at, updated_at, title, steps, child_runs, digest


def _decode_tool_call_proto(
    raw_call: bytes,
) -> tuple[str, HarnessId, str, str, bool]:
    call_fields = decode_fields(raw_call)
    call_id = first_text(call_fields, 1) or "call-unknown"
    raw_name = first_text(call_fields, 2) or "unknown_tool"
    args_json = first_text(call_fields, 3) or "{}"
    has_sig = any(all_bytes(call_fields, fnum) for fnum in (4, 5))
    src_harness, decoded_tool, _ = decode_tool_name(raw_name, "antigravity")
    return call_id, src_harness, decoded_tool, args_json, has_sig


def _decode_user_input_text(nested: tuple[ProtoField, ...]) -> str:
    direct = first_text(nested, 2)
    if direct is not None:
        return direct
    item_texts: list[str] = []
    for raw_item in all_bytes(nested, 1):
        try:
            item_fields = decode_fields(raw_item)
            sub_text = first_text(item_fields, 1)
            if sub_text is not None:
                item_texts.append(sub_text)
                continue
        except CorruptSessionError:
            pass
        try:
            item_texts.append(raw_item.decode("utf-8"))
        except UnicodeDecodeError:
            continue
    return "\n".join(item_texts)


def _decode_planner_thinking(nested: tuple[ProtoField, ...]) -> tuple[str, bool]:
    has_opaque = any(all_bytes(nested, fnum) for fnum in (9, 10, 14))
    thinking_parts: list[str] = []
    for raw_think in all_bytes(nested, 3):
        try:
            decoded = raw_think.decode("utf-8")
        except UnicodeDecodeError:
            has_opaque = True
            continue
        if decoded.strip():
            thinking_parts.append(decoded.strip())
    return "\n".join(thinking_parts), has_opaque


def _decode_timestamp_bytes(ts_blob: bytes | None) -> str | None:
    if not ts_blob:
        return None
    try:
        ts_fields = decode_fields(ts_blob)
        seconds = first_varint(ts_fields, 1)
        if seconds is None:
            return None
        nanos = first_varint(ts_fields, 2) or 0
        dt = datetime.fromtimestamp(seconds, tz=UTC).replace(microsecond=min(999_999, nanos // 1_000))
        return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except (CorruptSessionError, OverflowError, OSError, ValueError):
        return None


def _extract_step_timestamp(metadata: bytes | None, fields: tuple[ProtoField, ...]) -> str | None:
    meta_bytes = metadata or first_bytes(fields, 5)
    if not meta_bytes:
        return None
    try:
        meta_fields = decode_fields(meta_bytes)
    except CorruptSessionError:
        return None
    return _decode_timestamp_bytes(first_bytes(meta_fields, 8)) or _decode_timestamp_bytes(
        first_bytes(meta_fields, 1)
    )


def _extract_archive_path_from_summary(summary: str) -> str | None:
    for line in summary.splitlines():
        stripped = line.strip()
        if stripped.startswith("Archive: "):
            candidate = stripped.removeprefix("Archive: ").strip()
            if candidate:
                return candidate
    return None


def _has_compact_slash_item(nested: tuple[ProtoField, ...]) -> bool:
    for raw_item in all_bytes(nested, 3):
        try:
            f2 = first_bytes(decode_fields(raw_item), 2)
            f27 = first_bytes(decode_fields(f2), 27) if f2 else None
            f1 = first_bytes(decode_fields(f27), 1) if f27 else None
            cmd_name = first_text(decode_fields(f1), 1) if f1 else None
            if cmd_name == "compact":
                return True
        except CorruptSessionError:
            continue
    return False


def _is_compact_command_step(nested: tuple[ProtoField, ...], cleaned_text: str) -> bool:
    stripped = cleaned_text.strip()
    if stripped == "/compact":
        return True
    return stripped.startswith("/compact") and _has_compact_slash_item(nested)


class _AgyParseState:
    def __init__(
        self,
        session_id: str,
        subagents: list[SubagentRunEvent],
        attachments_dir: Path | None = None,
        brain_dirs: Sequence[Path] = (),
    ) -> None:
        self.session_id = session_id
        self.subagents_by_id = {run.subagent_id: run for run in subagents}
        self.consumed_subagents: set[str] = set()
        self.attachments_dir = attachments_dir
        self.brain_dirs = tuple(brain_dirs)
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

    def handle_user_step(self, step_idx: int, fields: tuple[ProtoField, ...]) -> None:
        nested_bytes = first_bytes(fields, 19)
        if not nested_bytes:
            return
        nested = decode_fields(nested_bytes)
        raw_text = _decode_user_input_text(nested)
        if "<rehitch-" not in raw_text and _is_compact_command_step(nested, raw_text):
            return
        next_turn = max(0, self.turn_index + 1)
        cleaned = self.handle_text_with_embedded(raw_text, next_turn)
        cleaned, attachments = extract_antigravity_attachments(cleaned, self.attachments_dir)
        notes, media = read_step_media(nested_bytes, self.brain_dirs)
        cleaned, attachments = "\n".join([*([cleaned] if cleaned else []), *notes]), (*attachments, *media)
        if not attachments and _is_compact_command_step(nested, cleaned):
            return
        self.turn_index = next_turn
        self.events.append(
            UserMessageEvent(
                text=cleaned,
                attachments=attachments,
                turn_index=next_turn,
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=self.session_id,
                    record_index=step_idx,
                    native_record_type="user_input",
                ),
            )
        )

    def handle_checkpoint_step(
        self,
        step_idx: int,
        metadata: bytes | None,
        fields: tuple[ProtoField, ...],
    ) -> None:
        cp_bytes = first_bytes(fields, 30)
        if not cp_bytes:
            return
        try:
            cp_fields = decode_fields(cp_bytes)
        except CorruptSessionError:
            return
        summary_text = first_text(cp_fields, 5) or ""
        if not summary_text.strip():
            return
        manual_flag = first_varint(cp_fields, 24)
        self.events.append(
            CompactionEvent(
                summary_text=summary_text,
                archive_path=_extract_archive_path_from_summary(summary_text),
                auto=(manual_flag != 1),
                timestamp=_extract_step_timestamp(metadata, fields),
                turn_index=max(0, self.turn_index),
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=self.session_id,
                    record_index=step_idx,
                    native_record_type="checkpoint",
                ),
            )
        )

    def handle_planner_step(self, step_idx: int, fields: tuple[ProtoField, ...]) -> None:
        nested_bytes = first_bytes(fields, 20)
        if not nested_bytes:
            return
        nested = decode_fields(nested_bytes)
        turn_idx = max(0, self.turn_index)

        thinking_text, has_opaque = _decode_planner_thinking(nested)
        call_blobs = all_bytes(nested, 7)
        decoded_calls: list[tuple[str, HarnessId, str, str, int, int]] = []
        for block_idx, raw_call in enumerate(call_blobs):
            call_id, src_h, decoded_tool, args_json, call_has_sig = _decode_tool_call_proto(raw_call)
            if call_has_sig:
                has_opaque = True
            decoded_calls.append((call_id, src_h, decoded_tool, args_json, step_idx, block_idx))

        if thinking_text or has_opaque:
            self.events.append(
                ReasoningSummaryEvent(
                    summary_text=thinking_text,
                    opaque_signature_omitted=has_opaque,
                    turn_index=turn_idx,
                    provenance=ProvenanceRef(
                        source_harness="antigravity",
                        source_session_id=self.session_id,
                        record_index=step_idx,
                        native_record_type="planner_thinking" if thinking_text else "planner_thought_signature",
                    ),
                )
            )

        raw_response = first_text(nested, 8)
        if raw_response is None:
            raw_response = first_text(nested, 1)
        if raw_response is not None:
            cleaned = self.handle_text_with_embedded(raw_response, turn_idx)
            if cleaned or (raw_response == "" and not decoded_calls):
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

        self.pending_calls.extend(decoded_calls)

    def _pop_pending_call(
        self,
        target_call_id: str | None,
        preferred_tool: str | None = None,
    ) -> tuple[str, HarnessId, str, str] | None:
        if not self.pending_calls:
            return None
        if target_call_id:
            for pos, entry in enumerate(self.pending_calls):
                if entry[0] == target_call_id:
                    self.pending_calls.pop(pos)
                    return entry[0], entry[1], entry[2], entry[3]
        if preferred_tool:
            for pos, entry in enumerate(self.pending_calls):
                if entry[2] == preferred_tool:
                    self.pending_calls.pop(pos)
                    return entry[0], entry[1], entry[2], entry[3]
        entry = self.pending_calls.pop(0)
        return entry[0], entry[1], entry[2], entry[3]

    def _extract_meta_call(
        self,
        metadata: bytes | None,
        fields: tuple[ProtoField, ...],
    ) -> tuple[str, HarnessId, str, str] | None:
        meta_bytes = metadata or first_bytes(fields, 5)
        if not meta_bytes:
            return None
        try:
            native_call = first_bytes(decode_fields(meta_bytes), 4)
            if native_call:
                cid, src_h, tname, ajson, _ = _decode_tool_call_proto(native_call)
                return cid, src_h, tname, ajson
        except CorruptSessionError:
            return None
        return None

    def handle_generic_step(
        self,
        step_idx: int,
        status: int,
        metadata: bytes | None,
        fields: tuple[ProtoField, ...],
    ) -> None:
        nested_bytes = first_bytes(fields, 140)
        call_from_meta = self._extract_meta_call(metadata, fields)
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
                    args_dict[k] = load_json(v)
                except json.JSONDecodeError:
                    args_dict[k] = v
        if args_dict and args_json == "{}":
            args_json = json.dumps(args_dict, ensure_ascii=False, separators=(",", ":"), sort_keys=True)

        dec_src, dec_name, clean_out = decode_tool_name(tool_name, "antigravity", raw_out)
        clean_out, out_attachments = extract_antigravity_attachments(clean_out, self.attachments_dir)
        notes, media = read_step_media(res_bytes, self.brain_dirs)
        clean_out, out_attachments = "\n".join([*([clean_out] if clean_out else []), *notes]), (*out_attachments, *media)
        final_src = src_h if src_h != "antigravity" else dec_src
        self.events.append(
            ToolExchangeEvent(
                call_id=call_id,
                tool_name=dec_name,
                source_harness=final_src,
                arguments_json=args_json,
                output_text=clean_out,
                output_attachments=out_attachments,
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

    def _decode_conservative_strings(
        self,
        sub_bytes: bytes | None,
    ) -> tuple[dict[str, str], str | None]:
        if sub_bytes is None:
            return {}, None
        try:
            sub_fields = decode_fields(sub_bytes)
        except CorruptSessionError:
            return {}, sub_bytes.decode("utf-8", errors="replace")
        strings: dict[str, str] = {}
        for f in sub_fields:
            if f.wire_type == WIRE_BYTES and isinstance(f.value, bytes):
                try:
                    text_val = f.value.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                if text_val.strip():
                    strings[f"f{f.field_number}"] = text_val
        return strings, None

    def handle_conservative_step(
        self,
        step_idx: int,
        step_type: int,
        status: int,
        metadata: bytes | None,
        fields: tuple[ProtoField, ...],
    ) -> None:
        tool_label, expected_fnum = CONSERVATIVE_TOOL_STEPS[step_type]
        strings, plain_fallback = self._decode_conservative_strings(first_bytes(fields, expected_fnum))
        tool_name = strings.get("f2") if step_type == 38 and "f2" in strings else tool_label
        call_from_meta = self._extract_meta_call(metadata, fields)
        meta_call_id = call_from_meta[0] if call_from_meta else None
        matched = self._pop_pending_call(meta_call_id, preferred_tool=tool_name)
        chosen = matched or call_from_meta or (f"agy-{tool_label}-{step_idx}", "antigravity", tool_name, "{}")
        call_id, src_h, matched_name, matched_args = chosen
        tool_name = matched_name or tool_name

        if plain_fallback is not None:
            out_text = plain_fallback
            args_payload: dict[str, str] = {}
        else:
            out_text = strings.get("f8") or strings.get("f3") or ""
            args_payload = {k: v for k, v in strings.items() if k not in {"f8", "f3"}}
            if not out_text and "f2" in strings and len(strings) == 1:
                out_text = strings["f2"]
                args_payload = {}

        args_json = (
            matched_args
            if matched_args != "{}"
            else json.dumps(args_payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        )
        self.events.append(
            ToolExchangeEvent(
                call_id=call_id,
                tool_name=tool_name or tool_label,
                source_harness=src_h,
                arguments_json=args_json,
                output_text=out_text,
                is_error=(status != STATUS_DONE),
                turn_index=max(0, self.turn_index),
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=self.session_id,
                    record_index=step_idx,
                    native_record_type=tool_label,
                    native_id=call_id,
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


def _canonical_jetski_args(raw: object) -> str:
    if isinstance(raw, str):
        try:
            loaded = load_json(raw)
            if isinstance(loaded, dict):
                return json.dumps(loaded, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        except json.JSONDecodeError:
            pass
        return json.dumps({"raw_input": raw}, ensure_ascii=False, separators=(",", ":"))
    if isinstance(raw, Mapping):
        return json.dumps(dict(raw), ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return "{}"


class _JetskiParser:
    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.cwd: str | None = None
        self.title: str | None = None
        self.started_at: str | None = None
        self.updated_at: str | None = None
        self.primary_model: str | None = None
        self.current_model: str | None = None
        self.events: list[TimelineEvent] = []
        self.origins: list[OriginStamp] = []
        self.inferred_switch_ids: set[int] = set()
        self.turn_idx = -1

    def _absorb_embedded(self, text: str, turn_idx: int) -> str:
        orgs, embedded, cleaned = extract_embedded_rehitch_items(text)
        for stamp in orgs:
            if stamp not in self.origins:
                self.origins.append(stamp)
        self.events.extend(ev.model_copy(update={"turn_index": turn_idx}) for ev in embedded)
        return cleaned

    def _record_model(self, model: str | None, idx: int, ts: str | None) -> None:
        if not model:
            return
        if self.primary_model is None:
            self.primary_model = model
        if self.current_model is not None and self.current_model != model:
            sw = StateSwitchEvent(
                switch_type="model",
                previous_value=self.current_model,
                new_value=model,
                timestamp=ts,
                turn_index=max(0, self.turn_idx),
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=self.session_id,
                    record_index=idx,
                    native_record_type="jetski_model_switch",
                ),
            )
            self.inferred_switch_ids.add(id(sw))
            self.events.append(sw)
        self.current_model = model

    def _handle_tool(self, idx: int, rec: Mapping[str, object], text: str, ts: str | None) -> None:
        raw_name = str(rec.get("tool_name") or rec.get("name") or "tool")
        raw_out = str(rec.get("output") or text)
        src_h, dec_name, clean_out = decode_tool_name(raw_name, "antigravity", raw_out)
        self.events.append(
            ToolExchangeEvent(
                call_id=str(rec.get("call_id") or f"jetski-call-{idx}"),
                tool_name=dec_name,
                source_harness=src_h,
                arguments_json=_canonical_jetski_args(rec.get("arguments")),
                output_text=clean_out,
                is_error=bool(rec.get("is_error", False)),
                timestamp=ts,
                turn_index=max(0, self.turn_idx),
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=self.session_id,
                    record_index=idx,
                    native_record_type="jetski_tool",
                ),
            )
        )

    def _handle_subagent(self, idx: int, rec: Mapping[str, object], text: str, ts: str | None) -> None:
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
        raw_status = str(rec.get("status") or "completed").lower()
        status = cast(
            Literal["completed", "failed", "killed", "interrupted"],
            raw_status if raw_status in _VALID_SUBAGENT_STATUSES else _map_subagent_status(raw_status),
        )
        self.events.append(
            SubagentRunEvent(
                subagent_id=str(rec.get("subagent_id") or f"jetski-sub-{idx}"),
                role_or_name=str(rec.get("role_or_name") or rec.get("role") or "subagent"),
                model=str(rec.get("model")) if isinstance(rec.get("model"), str) else None,
                prompt=str(rec.get("prompt") or text),
                status=status,
                tool_steps=step_objs,
                final_output=str(rec.get("final_output") or ""),
                timestamp=ts,
                turn_index=max(0, self.turn_idx),
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=self.session_id,
                    record_index=idx,
                    native_record_type="jetski_subagent",
                ),
            )
        )

    def _update_header_meta(self, rec: Mapping[str, object]) -> tuple[str | None, str | None]:
        raw_cwd = rec.get("cwd")
        if isinstance(raw_cwd, str) and raw_cwd.strip():
            self.cwd = raw_cwd.strip()
        raw_title = rec.get("title")
        if isinstance(raw_title, str) and raw_title.strip():
            self.title = raw_title.strip()
        raw_ts = rec.get("timestamp")
        ts = _normalize_iso_timestamp(raw_ts) if isinstance(raw_ts, str) else None
        if ts:
            self.started_at = self.started_at or ts
            self.updated_at = ts
        raw_model = rec.get("model")
        model = raw_model.strip() if isinstance(raw_model, str) and raw_model.strip() else None
        return ts, model

    def _handle_reasoning(self, idx: int, rec: Mapping[str, object], text: str, ts: str | None, model: str | None) -> None:
        if not text.strip():
            return
        self.events.append(
            ReasoningSummaryEvent(
                summary_text=text.strip(),
                opaque_signature_omitted=bool(rec.get("signature") or rec.get("thoughtSignature")),
                model=model or self.current_model,
                timestamp=ts,
                turn_index=max(0, self.turn_idx),
                provenance=ProvenanceRef(
                    source_harness="antigravity",
                    source_session_id=self.session_id,
                    record_index=idx,
                    native_record_type="jetski_reasoning",
                ),
            )
        )

    def handle_record(self, idx: int, rec: Mapping[str, object]) -> None:
        ts, model = self._update_header_meta(rec)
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
        elif role in {"reasoning", "thinking", "thought"}:
            self._handle_reasoning(idx, rec, text, ts, model)
        elif role in {"assistant", "model"}:
            self._record_model(model, idx, ts)
            cleaned = self._absorb_embedded(text, max(0, self.turn_idx))
            if cleaned:
                self.events.append(
                    AssistantMessageEvent(
                        text=cleaned,
                        model=model,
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
            self._handle_tool(idx, rec, text, ts)
        elif role in {"subagent", "invoke_subagent"}:
            self._handle_subagent(idx, rec, text, ts)


def _jetski_session_root(transcript_path: Path) -> tuple[str, Path]:
    parts = transcript_path.parts
    if ".system_generated" in parts:
        sys_idx = parts.index(".system_generated")
        if sys_idx >= 1:
            session_dir = Path(*parts[:sys_idx])
            return session_dir.name, session_dir
    session_dir = transcript_path.parent.parent.parent
    return session_dir.name, session_dir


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

    session_id, session_dir = _jetski_session_root(transcript_path)
    effective_app_home = session_dir.parent.parent if session_dir.parent.name == "brain" else antigravity_home
    parser = _JetskiParser(session_id)
    for idx, rec in enumerate(records):
        parser.handle_record(idx, rec)

    explicit_switches = {
        (ev.turn_index, ev.switch_type, ev.new_value)
        for ev in parser.events
        if isinstance(ev, StateSwitchEvent) and id(ev) not in parser.inferred_switch_ids
    }
    filtered = [
        ev
        for ev in parser.events
        if not (
            isinstance(ev, StateSwitchEvent)
            and id(ev) in parser.inferred_switch_ids
            and (ev.turn_index, ev.switch_type, ev.new_value) in explicit_switches
        )
    ]

    all_events = _merge_sidecar_events(
        filtered, parser.origins, effective_app_home, parser.cwd, session_id, parser.updated_at
    )
    return CanonicalSession(
        session_id=session_id,
        source_harness="antigravity",
        source_path=str(transcript_path),
        source_sha256=sha_hex,
        cwd=parser.cwd,
        title=parser.title,
        started_at=parser.started_at,
        updated_at=parser.updated_at,
        primary_model=parser.primary_model,
        origin_chain=tuple(parser.origins),
        events=all_events,
        raw_record_count=len(records),
    )


def _norm_artifact_kind(kind: str) -> str:
    return "task_checklist" if kind in {"todo_list", "task_checklist"} else kind


def _merge_sidecar_events(
    events: Sequence[TimelineEvent],
    origins: Sequence[OriginStamp],
    antigravity_home: Path,
    cwd: str | None,
    session_id: str,
    updated_at: str | None = None,
    brain_homes: Sequence[Path] = (),
) -> tuple[TimelineEvent, ...]:
    allow_host_memories = _has_post_transfer_activity(events, origins, updated_at)
    existing_mem = {(ev.scope, ev.title) for ev in events if isinstance(ev, MemorySnapshotEvent)}
    sidecar_memories = (
        [
            mem
            for mem in read_knowledge_memories(antigravity_home, cwd, session_id)
            if (mem.scope, mem.title) not in existing_mem
        ]
        if allow_host_memories
        else []
    )

    existing_art_keys = {
        (ev.artifact_kind, ev.source_relpath)
        for ev in events
        if isinstance(ev, ArtifactSnapshotEvent)
    }
    existing_art_bodies = {
        (_norm_artifact_kind(ev.artifact_kind), ev.content.strip())
        for ev in events
        if isinstance(ev, ArtifactSnapshotEvent)
    }
    existing_art_kinds = {
        _norm_artifact_kind(ev.artifact_kind)
        for ev in events
        if isinstance(ev, ArtifactSnapshotEvent)
    }
    sidecar_artifacts: list[ArtifactSnapshotEvent] = []
    found: dict[str, ArtifactSnapshotEvent] = {}
    for home in brain_homes or (antigravity_home,):
        for art in read_brain_artifacts(home, session_id):
            found.setdefault(art.title, art)
    for art in found.values():
        if (art.artifact_kind, art.source_relpath) in existing_art_keys:
            continue
        norm_kind = _norm_artifact_kind(art.artifact_kind)
        if (norm_kind, art.content.strip()) in existing_art_bodies:
            continue
        if origins and not allow_host_memories and norm_kind in existing_art_kinds:
            continue
        sidecar_artifacts.append(art)
    return (*sidecar_memories, *sidecar_artifacts, *events)


def _read_antigravity_db(
    session_path: Path,
    antigravity_cli_home: Path,
    antigravity_home: Path,
    max_source_bytes: int,
    max_records: int,
    include_children: bool = True,
) -> CanonicalSession:
    session_id, cwd, git_branch, started_at, updated_at, title, steps, child_runs, digest = _read_sqlite_payload(
        session_path,
        antigravity_cli_home,
        max_source_bytes,
        max_records,
        include_children=include_children,
    )
    if not steps:
        raise CorruptSessionError(f"Empty Antigravity step table in {session_path}")

    brain_dirs = find_brain_dirs(antigravity_cli_home, antigravity_home, session_id)
    attachments_dir = next((folder / "attachments" for folder in brain_dirs if (folder / "attachments").is_dir()), None)
    state = _AgyParseState(
        session_id=session_id,
        subagents=child_runs,
        attachments_dir=attachments_dir,
        brain_dirs=brain_dirs,
    )
    for step_idx, step_type, status, metadata, payload in steps:
        fields = decode_fields(payload)
        if step_type == STEP_USER_INPUT:
            state.handle_user_step(step_idx, fields)
        elif step_type == STEP_PLANNER_RESPONSE:
            state.handle_planner_step(step_idx, fields)
        elif step_type == STEP_CHECKPOINT:
            state.handle_checkpoint_step(step_idx, metadata, fields)
        elif step_type == STEP_GENERIC:
            state.handle_generic_step(step_idx, status, metadata, fields)
        elif step_type in CONSERVATIVE_TOOL_STEPS:
            state.handle_conservative_step(step_idx, step_type, status, metadata, fields)

    state.finalize_unmatched_and_subagents()
    all_events = _merge_sidecar_events(
        state.events,
        state.origins,
        antigravity_home,
        cwd,
        session_id,
        updated_at,
        brain_homes=[folder.parent.parent for folder in brain_dirs],
    )
    return CanonicalSession(
        session_id=session_id,
        source_harness="antigravity",
        source_path=str(session_path),
        source_sha256=digest,
        cwd=cwd,
        git_branch=git_branch,
        title=title,
        started_at=started_at,
        updated_at=updated_at or started_at,
        cli_version="1.5.31",
        origin_chain=tuple(state.origins),
        events=all_events,
        raw_record_count=len(steps),
    )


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
    CanonicalSession
        Complete parsed canonical timeline with provenance, tools, artifacts, and memories.


    Raises
    ------
    None.

    """

    if session_path.suffix != ".db":
        return _read_jetski_transcript(
            session_path,
            antigravity_home,
            max_source_bytes,
            max_record_bytes,
            max_records,
        )
    return _read_antigravity_db(
        session_path=session_path,
        antigravity_cli_home=antigravity_cli_home,
        antigravity_home=antigravity_home,
        max_source_bytes=max_source_bytes,
        max_records=max_records,
        include_children=True,
    )
