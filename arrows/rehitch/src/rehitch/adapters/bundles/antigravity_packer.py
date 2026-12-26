import json
import shutil
import sqlite3
import tempfile
import uuid
from collections.abc import Callable, Mapping
from contextlib import closing
from pathlib import Path

from rehitch.adapters.bundles.antigravity_family import (
    BundledChild,
    find_descendants,
    is_replaceable_id,
    name_family_anew,
    pack_child,
    read_children,
    rename_ids_in_database,
)
from rehitch.adapters.filesystem import (
    is_safe_file_name,
    is_safe_relpath,
    path_to_file_uri,
    read_bounded_bytes,
    storable_relpath,
)
from rehitch.adapters.harnesses.antigravity.adapter import (
    SUPPORTED_AGY_VERSIONS,
    _probe_agy_binary,
    _summary_index,
    _SUPPORTED_VERSION_RE,
)
from rehitch.adapters.harnesses.antigravity.brain_io import (
    IMPORTED_MEMORIES_FILE,
    add_missing_memories,
    find_brain_dirs,
    write_brain_artifacts,
)
from rehitch.adapters.harnesses.antigravity.db_installer import (
    _reencode_raw_field,
    install_antigravity_database,
)
from rehitch.adapters.harnesses.antigravity.domain_to_native import (
    CONVERSATION_DB_USER_VERSION,
    PROJECT_ID,
    build_timestamp_proto,
    build_workspace_proto,
)
from rehitch.adapters.harnesses.antigravity.native_to_domain import (
    CHILD_CONVERSATION_RECORD,
    _copy_sqlite_snapshot,
    _decode_trajectory_git_branch,
    _decode_trajectory_metadata,
    _open_sqlite_snapshot,
    _read_antigravity_db,
)
from rehitch.adapters.harnesses.antigravity.proto_wire import (
    decode_fields,
    field_bytes,
    field_text,
    field_varint,
)
from rehitch.core.config import RehitchConfig
from rehitch.core.json_text import load_json
from rehitch.core.logging import get_package_logger
from rehitch.domain.exceptions import (
    CorruptSessionError,
    TargetConflictError,
    UnsupportedVersionError,
)
from rehitch.domain.interfaces import INativeSessionPacker, ITransactionJournal
from rehitch.domain.schemas.bundles import (
    ImportOptions,
    NativePayloadFile,
    NativeSessionPackage,
)
from rehitch.domain.schemas.events import ReasoningSummaryEvent, SubagentRunEvent
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.text import replace_lone_surrogate_escapes
from rehitch.domain.schemas.transfers import WrittenTarget
from rehitch.services.bundles import choose_target_session_id, rename_session_ids

_MAX_BRAIN_FILE_BYTES = 16_777_216
_MAX_META_BLOB_BYTES = 1_048_576
# SQLite writes these words itself, so the text of every plain table and index in a schema starts with them.
_PLAIN_STATEMENTS = ("CREATE TABLE ", "CREATE INDEX ", "CREATE UNIQUE INDEX ")
# A transfer writes a memory into the transcript behind this tag.
_MEMORY_BLOCK = b'kind="memory_snapshot"'

logger = get_package_logger("adapters.bundles")


def _read_summary_meta(
    cli_home: Path,
    session_id: str,
    session: CanonicalSession,
) -> dict[str, object]:
    meta: dict[str, object] = {
        "title": session.title or "",
        "preview": "",
        "last_modified_time": session.updated_at or session.started_at or "",
        "created_time": session.started_at or session.updated_at or "",
        "git_branch": session.git_branch or "",
    }
    summary_db = cli_home / "conversation_summaries.db"
    if not summary_db.is_file() or summary_db.is_symlink():
        return meta
    try:
        tmp_dir, snapshot, _ = _copy_sqlite_snapshot(summary_db, 67_108_864)
    except CorruptSessionError:
        return meta
    try:
        with closing(_open_sqlite_snapshot(snapshot)) as conn:
            row = conn.execute(
                "SELECT title, preview, last_modified_time FROM conversation_summaries WHERE conversation_id = ?",
                (session_id,),
            ).fetchone()
            if row is not None:
                if isinstance(row[0], str) and row[0].strip():
                    meta["title"] = row[0]
                if isinstance(row[1], str) and row[1].strip():
                    meta["preview"] = row[1]
                if isinstance(row[2], str) and row[2].strip():
                    meta["last_modified_time"] = row[2]
    except sqlite3.Error:
        return meta
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return meta


def _collect_brain_files(brain_dir: Path, max_total_bytes: int) -> list[NativePayloadFile]:
    out: list[NativePayloadFile] = []
    used = 0
    for candidate in sorted(brain_dir.rglob("*")):
        if not candidate.is_file() or candidate.is_symlink():
            continue
        rel_parts = candidate.relative_to(brain_dir).parts
        if ".system_generated" in rel_parts:
            continue
        rel_posix = "/".join(rel_parts)
        if not is_safe_relpath(rel_posix):
            continue
        try:
            data, _ = read_bounded_bytes(
                candidate,
                max_source_bytes=min(_MAX_BRAIN_FILE_BYTES, max(1, max_total_bytes - used)),
                reject_symlink=True,
            )
        except CorruptSessionError:
            continue
        used += len(data)
        out.append(
            NativePayloadFile(
                arcname=f"native/antigravity/brain/{rel_posix}",
                role="artifact",
                sidecar_kind="brain_file",
                relpath=rel_posix,
                data=data,
            )
        )
    return out


def _rewrite_meta_blob(
    raw_blob: bytes | None,
    target_session_id: str,
    ws_uri: str,
    git_branch: str | None,
    created_ts: str | None,
) -> bytes:
    ws_proto = build_workspace_proto(ws_uri, git_branch)
    if not raw_blob:
        return (
            field_bytes(1, ws_proto)
            + field_bytes(2, build_timestamp_proto(created_ts))
            + field_text(3, str(uuid.uuid4()))
            + field_text(6, target_session_id)
            + field_text(7, ws_uri)
            + field_text(18, PROJECT_ID)
            + field_varint(25, 2)
        )
    kept: list[bytes] = []
    for field in decode_fields(raw_blob):
        if field.field_number in {1, 6, 7}:
            continue
        kept.append(_reencode_raw_field(field.field_number, field.wire_type, field.value))
    kept.append(field_bytes(1, ws_proto))
    kept.append(field_text(6, target_session_id))
    kept.append(field_text(7, ws_uri))
    blob = b"".join(kept)
    if len(blob) > _MAX_META_BLOB_BYTES:
        # A copy goes into the summary database of all conversations, which every listing reads.
        raise CorruptSessionError("Bundled Antigravity DB metadata is larger than any conversation needs.")
    return blob


def _reason_to_refuse(db_path: Path) -> str | None:
    try:
        with closing(_open_sqlite_snapshot(db_path)) as conn:
            # SQLite runs parts of a schema while it loads it, so nothing beyond one operation on stored values may load.
            conn.setlimit(sqlite3.SQLITE_LIMIT_FUNCTION_ARG, 0)
            conn.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 2)
            conn.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 10_000)
            conn.set_progress_handler(lambda: 1, 10_000)
            # In this mode SQLite lists even the statements it will not load, so the message can quote one.
            conn.execute("PRAGMA writable_schema = ON")
            # A crafted index on the schema table could answer in its place and leave a view out.
            schema = conn.execute(
                "SELECT CAST(name AS TEXT), CAST(sql AS TEXT) FROM sqlite_master NOT INDEXED"
            ).fetchall()
            for _, sql in schema:
                if sql and not sql.startswith(_PLAIN_STATEMENTS):
                    return f"its schema holds {sql[:80]!r}"
            conn.execute("PRAGMA writable_schema = RESET")
            conn.execute("SELECT 1 FROM sqlite_master")
            for name, _ in schema:
                quoted = name.replace('"', '""')
                computed = [row[1] for row in conn.execute(f'PRAGMA table_xinfo("{quoted}")') if row[6]]
                if computed:
                    column = f"{name}.{computed[0]}"
                    return f"it computes the column {column!r}"
            conn.set_progress_handler(None, 0)
            # A page with two owners lets a write to a table change the schema, and an index can differ from its table.
            (verdict,) = conn.execute("PRAGMA integrity_check(1)").fetchone()
    except sqlite3.Error as exc:
        return f"SQLite does not load it within the limits of a plain schema, {str(exc)!r}"
    return None if verdict == "ok" else f"SQLite finds it damaged, {verdict.splitlines()[-1]!r}"


def _rewrite_antigravity_db(
    raw_db: bytes,
    target_session_id: str,
    target_trajectory_id: str,
    effective_cwd: str,
    git_branch: str | None,
    created_ts: str | None,
    renamed_ids: Mapping[str, str],
    max_bytes: int,
) -> tuple[bytes, bytes, int, int]:
    ws_uri = path_to_file_uri(effective_cwd)
    with tempfile.TemporaryDirectory(prefix="rehitch-agy-unpack-") as tmp_dir:
        work_db = Path(tmp_dir) / "session.db"
        work_db.write_bytes(raw_db)
        reason = _reason_to_refuse(work_db)
        if reason is not None:
            raise CorruptSessionError(
                f"Refusing the Antigravity database in this bundle, because {reason}. Only sound, plain tables and "
                "indexes are restored, since anything else can run SQL on this machine. Re-run with --mode canonical "
                "to import the bundle's neutral copy instead, which never opens this database."
            )
        try:
            with closing(_open_sqlite_snapshot(work_db)) as conn:
                conn.execute(f"PRAGMA user_version = {CONVERSATION_DB_USER_VERSION}")
                conn.execute("PRAGMA journal_mode = WAL")
                rename_ids_in_database(conn, renamed_ids, max_bytes)
                first_row = conn.execute(
                    "SELECT trajectory_id, cascade_id, trajectory_type, source FROM trajectory_meta"
                ).fetchone()
                if first_row is None:
                    raise CorruptSessionError("Bundled Antigravity DB has empty trajectory_meta.")
                trajectory_type, source = first_row[2], first_row[3]
                if not isinstance(trajectory_type, int) or not isinstance(source, int):
                    raise CorruptSessionError("Bundled Antigravity DB has no numeric trajectory type and source.")
                conn.execute("DELETE FROM trajectory_meta")
                conn.execute(
                    "INSERT INTO trajectory_meta (trajectory_id, cascade_id, trajectory_type, source) "
                    "VALUES (?, ?, ?, ?)",
                    (target_trajectory_id, target_session_id, trajectory_type, source),
                )
                if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'parent_references'").fetchone():
                    conn.execute("DELETE FROM parent_references")
                if any(column[1] == "permissions" for column in conn.execute("PRAGMA table_info(steps)")):
                    conn.execute("UPDATE steps SET permissions = NULL WHERE permissions IS NOT NULL")
                meta_row = conn.execute(
                    "SELECT data FROM trajectory_metadata_blob WHERE id = 'main'"
                ).fetchone()
                old_blob = meta_row[0] if meta_row is not None else None
                if not isinstance(old_blob, bytes | None):
                    raise CorruptSessionError("Bundled Antigravity DB metadata is not stored as bytes.")
                new_blob = _rewrite_meta_blob(
                    old_blob, target_session_id, ws_uri, git_branch, created_ts
                )
                conn.execute(
                    "INSERT OR REPLACE INTO trajectory_metadata_blob (id, data) VALUES ('main', ?)",
                    (new_blob,),
                )
                stats_row = conn.execute(
                    "SELECT COUNT(*), COALESCE(MAX(CASE WHEN step_type = 14 THEN idx END), -1) FROM steps"
                ).fetchone()
                step_count = int(stats_row[0]) if stats_row is not None else 0
                last_user_idx = int(stats_row[1]) if stats_row is not None else -1
                conn.commit()
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error as exc:
            raise CorruptSessionError(f"Failed rewriting bundled Antigravity DB: {exc}") from exc
        return work_db.read_bytes(), new_blob, step_count, last_user_idx


def _parse_summary_meta_file(package: NativeSessionPackage) -> Mapping[str, object]:
    meta_item = next((f for f in package.files if f.sidecar_kind == "summary_meta"), None)
    if meta_item is None:
        return {}
    try:
        loaded = load_json(replace_lone_surrogate_escapes(meta_item.data.decode("utf-8")))
        return loaded if isinstance(loaded, Mapping) else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}


def _refused_child(session_id: str, child_id: str, why: object) -> None:
    logger.warning("Exporting %s without its native files, because its child %s cannot travel. %s", session_id, child_id, why)


def _is_signed(db_path: Path, cli_home: Path, app_home: Path, config: RehitchConfig) -> bool:
    session = _read_antigravity_db(
        db_path, cli_home, app_home, config.max_source_bytes, config.max_records, include_children=False
    )
    return any(isinstance(event, ReasoningSummaryEvent) and event.opaque_signature_omitted for event in session.events)


class AntigravityNativePacker(INativeSessionPacker):

    """

    Native Antigravity SQLite `.db` and brain directory packer for bare cross-machine moves.


    Usage
    -----
    Configure with Antigravity CLI and app directories plus `RehitchConfig` bounds, then
    pass into `BundleService` for bare `antigravity -> bundle -> antigravity` restoration.
    ```python
    from pathlib import Path
    from rehitch.adapters.bundles import AntigravityNativePacker

    packer = AntigravityNativePacker(
        antigravity_cli_home=Path("~/.gemini/antigravity-cli").expanduser(),
        antigravity_home=Path("~/.gemini/antigravity").expanduser(),
    )
    ```

    """

    def __init__(
        self,
        antigravity_cli_home: Path,
        antigravity_home: Path,
        config: RehitchConfig | None = None,
        cli_version_probe: Callable[[], str | None] | None = None,
    ) -> None:

        """

        Bind Antigravity CLI store, brain store, size bounds, and optional CLI version probe.


        Parameters
        ----------
        antigravity_cli_home : Path
            Antigravity CLI root (`~/.gemini/antigravity-cli`).
        antigravity_home : Path
            Antigravity app root (`~/.gemini/antigravity`), read for brain files that are not in the CLI root.
        config : RehitchConfig | None
            Runtime byte bounds.
        cli_version_probe : Callable[[], str | None] | None
            Optional callable returning `agy --version` output for deterministic testing.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._cli_home = antigravity_cli_home
        self._app_home = antigravity_home
        self._config = config or RehitchConfig()
        self._version_probe = cli_version_probe

    def harness_id(self) -> HarnessId:

        """

        Return `"antigravity"` as this packer's harness identifier.


        Parameters
        ----------
        None.


        Returns
        -------
        HarnessId
            Literal `"antigravity"`.


        Raises
        ------
        None.

        """

        return "antigravity"

    def _probe_version(self) -> str | None:
        if self._version_probe is not None:
            return self._version_probe()
        return _probe_agy_binary()

    def _brain_files(self, session_id: str, max_bytes: int, include_memories: bool) -> list[NativePayloadFile]:
        found: dict[str | None, NativePayloadFile] = {}
        for folder in find_brain_dirs(self._cli_home, self._app_home, session_id):
            for item in _collect_brain_files(folder, max_bytes):
                if found.setdefault(item.relpath, item) is item:
                    max_bytes -= len(item.data)
        return [item for item in found.values() if include_memories or item.relpath != IMPORTED_MEMORIES_FILE]

    def _snapshot_child(
        self, child_id: str, max_bytes: int, include_memories: bool
    ) -> tuple[bytes, str | None, str | None, bool]:
        if not is_replaceable_id(child_id):
            raise CorruptSessionError("Its ID is not in the form Antigravity gives its own.")
        db_path = self._cli_home / "conversations" / f"{child_id}.db"
        tmp_dir, snapshot_path, _ = _copy_sqlite_snapshot(db_path, max_bytes)
        try:
            db_bytes = snapshot_path.read_bytes()
            # A trial run of the import, since a child that it refuses would stop the whole session there.
            _rewrite_antigravity_db(db_bytes, child_id, child_id, str(db_path.parent), None, None, {}, max_bytes)
            signed = _is_signed(snapshot_path, self._cli_home, self._app_home, self._config)
            with closing(_open_sqlite_snapshot(snapshot_path)) as conn:
                row = conn.execute("SELECT data FROM trajectory_metadata_blob WHERE id = 'main'").fetchone()
                told = conn.execute("SELECT 1 FROM steps WHERE instr(step_payload, ?)", (_MEMORY_BLOCK,)).fetchone()
        except sqlite3.Error as exc:
            raise CorruptSessionError(f"Its database cannot be read ({type(exc).__name__}).") from exc
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
        if told and not include_memories:
            raise CorruptSessionError("A transfer put memories into its transcript, and this export leaves memories out.")
        blob = row[0] if row is not None else None
        return db_bytes, _decode_trajectory_metadata(blob)[1], _decode_trajectory_git_branch(blob), signed

    def _pack_children(
        self, session: CanonicalSession, max_db_bytes: int, max_brain_bytes: int, include_memories: bool
    ) -> tuple[list[NativePayloadFile], bool] | None:
        family = find_descendants(self._cli_home, session.session_id)
        shown = {
            ev.subagent_id
            for ev in session.events
            if isinstance(ev, SubagentRunEvent)
            and ev.provenance.native_record_type == CHILD_CONVERSATION_RECORD
            and ev.provenance.source_session_id == session.session_id
        }
        started = {child.conversation_id for child in family if child.parent_conversation_id == session.session_id}
        if shown != started or (family and not is_replaceable_id(session.session_id)):
            # An import compares the runs with those of the neutral copy, so both have to name the same ones.
            _refused_child(session.session_id, min(shown ^ started, default="(all)"), "Its summary does not match the session.")
            return None
        files: list[NativePayloadFile] = []
        any_signed = False
        for number, child in enumerate(family, start=1):
            child_id = child.conversation_id
            try:
                db_bytes, created, branch, signed = self._snapshot_child(child_id, max_db_bytes, include_memories)
            except CorruptSessionError as exc:
                _refused_child(session.session_id, child_id, exc)
                return None
            brain_files = self._brain_files(child_id, max_brain_bytes, include_memories)
            max_db_bytes -= len(db_bytes)
            max_brain_bytes -= sum(len(item.data) for item in brain_files)
            files.extend(pack_child(number, child, created, branch, db_bytes, brain_files))
            any_signed = any_signed or signed
        return files, any_signed

    def pack_native(
        self,
        source_path: str,
        session: CanonicalSession,
        *,
        include_memories: bool,
    ) -> NativeSessionPackage | None:

        """

        Capture a WAL-consistent SQLite `.db` snapshot, summary metadata, and session brain files.


        Parameters
        ----------
        source_path : str
            Path to the source Antigravity `.db` conversation (returns `None` for IDE-only transcripts).
        session : CanonicalSession
            Loaded canonical session supplying identifier and metadata fallbacks.
        include_memories : bool
            Whether the memory file of the session's brain folder is captured (global knowledge items travel
            in canonical events to keep shared stores isolated).


        Returns
        -------
        package : NativeSessionPackage | None
            Captured native Antigravity package with every descendant conversation, or `None` when source
            is not a CLI `.db`, or it or a descendant has a database that an import refuses.


        Raises
        ------
        None.

        """

        db_path = Path(source_path)
        if db_path.suffix != ".db":
            return None
        tmp_dir, snapshot_path, _ = _copy_sqlite_snapshot(db_path, self._config.max_source_bytes)
        try:
            reason = _reason_to_refuse(snapshot_path)
            if reason is not None:
                logger.warning("Exporting %s without its native files, because %s", db_path, reason)
                return None
            db_bytes = snapshot_path.read_bytes()
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

        summary_meta = _read_summary_meta(self._cli_home, session.session_id, session)
        files: list[NativePayloadFile] = [
            NativePayloadFile(
                arcname="native/antigravity/session.db",
                role="native_primary",
                sidecar_kind="primary",
                relpath=db_path.name if is_safe_file_name(db_path.name) else None,
                data=db_bytes,
            ),
            NativePayloadFile(
                arcname="native/antigravity/summary.json",
                role="native_sidecar",
                sidecar_kind="summary_meta",
                relpath="summary.json",
                data=json.dumps(summary_meta, ensure_ascii=False, indent=2).encode("utf-8"),
            ),
        ]
        brain_files = self._brain_files(session.session_id, self._config.max_source_bytes, include_memories)
        files.extend(brain_files)
        children = self._pack_children(
            session,
            self._config.max_source_bytes - len(db_bytes),
            self._config.max_source_bytes - sum(len(item.data) for item in brain_files),
            include_memories,
        )
        if children is None:
            return None
        child_files, children_signed = children
        files.extend(child_files)
        return NativeSessionPackage(
            harness="antigravity",
            session_id=session.session_id,
            source_cwd=session.cwd,
            files=tuple(files),
            children_hold_signatures=children_signed,
        )

    def check_native(self, package: NativeSessionPackage) -> None:

        """

        Refuse a package whose databases an import would refuse, without writing anything.


        Parameters
        ----------
        package : NativeSessionPackage
            Native Antigravity payload extracted from a verified `.rehitch` archive.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        children = read_children(package.files, package.session_id)
        databases = [item.data for item in package.files if item.role == "native_primary"]
        for database in (*databases, *(child.database for child in children)):
            _rewrite_antigravity_db(
                database, package.session_id, package.session_id, str(self._cli_home), None, None, {}, self._config.max_source_bytes
            )

    def _refuse_stored_session(self, session_id: str) -> None:
        # The listing misses a conversation without a readable database, and a rollback leaves empty brain folders.
        folders = find_brain_dirs(self._cli_home, self._app_home, session_id)
        brain_files = (path for folder in folders for path in folder.rglob("*") if path.is_file())
        if any(brain_files) or session_id in _summary_index(self._cli_home):
            raise TargetConflictError(
                f"Antigravity already holds session '{session_id}'; re-run without --preserve-id to import a copy."
            )

    def _install_child(
        self,
        child: BundledChild,
        renamed_ids: Mapping[str, str],
        effective_cwd: str,
        journal: ITransactionJournal,
    ) -> list[str]:
        new_id = renamed_ids[child.summary.conversation_id]
        trajectory_id = str(uuid.uuid4())
        created_ts = child.created_time or None
        git_branch = child.git_branch or None
        db_bytes, meta_blob, step_count, last_user_idx = _rewrite_antigravity_db(
            child.database,
            target_session_id=new_id,
            target_trajectory_id=trajectory_id,
            effective_cwd=effective_cwd,
            git_branch=git_branch,
            created_ts=created_ts,
            renamed_ids=renamed_ids,
            max_bytes=self._config.max_source_bytes,
        )
        written: list[str] = []
        taken: set[str] = set()
        for item in child.brain_files:
            if not item.relpath or not is_safe_relpath(item.relpath):
                raise CorruptSessionError(f"Unsafe Antigravity brain path in bundle: {item.relpath!r}")
            dest = self._cli_home / "brain" / new_id / storable_relpath(item.relpath, taken)
            journal.write_bytes_exclusive(str(dest), item.data)
            written.append(str(dest))
        # The run in the parent falls back on title and preview, so neither gets a stand-in here.
        db_path, _ = install_antigravity_database(
            antigravity_cli_home=self._cli_home,
            target_session_id=new_id,
            db_bytes=db_bytes,
            title=rename_session_ids(child.summary.title, renamed_ids),
            preview=rename_session_ids(child.summary.preview, renamed_ids),
            step_count=step_count,
            last_user_input_idx=last_user_idx,
            effective_cwd=effective_cwd,
            timestamp=child.summary.last_modified_time or created_ts,
            journal=journal,
            trajectory_id=trajectory_id,
            meta_blob=meta_blob,
            created_timestamp=created_ts,
            git_branch=git_branch,
            parent_conversation_id=renamed_ids[child.summary.parent_conversation_id],
            nesting_depth=child.nesting_depth,
            agent_name=child.summary.agent_name,
            status=child.summary.status,
            killed=child.summary.killed,
        )
        return [db_path, *written]

    def unpack_native(
        self,
        package: NativeSessionPackage,
        canonical_session: CanonicalSession,
        effective_cwd: str,
        options: ImportOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:

        """

        Install a native Antigravity `.db` with remapped workspace URI, WAL summary row, brain files, and children.


        Parameters
        ----------
        package : NativeSessionPackage
            Native Antigravity payload extracted from a verified `.rehitch` archive.
        canonical_session : CanonicalSession
            Canonical session supplying fallback metadata and optional knowledge memories.
        effective_cwd : str
            Local Machine 2 workspace directory encoded into `file://` URIs.
        options : ImportOptions
            Import flags governing CLI version guard, ID preservation, and memory sync.
        journal : ITransactionJournal
            Transactional filesystem journal managing rollback and backups.


        Returns
        -------
        WrittenTarget
            Installed conversation DB path, updated caches, restored brain sidecars, and `agy` resume command.


        Raises
        ------
        UnsupportedVersionError
            When a detected `agy` CLI version sits outside tested minor release families.
        CorruptSessionError
            When the bundled SQLite DB is missing, invalid, or more than plain tables and indexes, a
            brain path is unsafe, the session ID cannot be preserved, or a child conversation does not
            descend from the session of the bundle.

        """

        detected = self._probe_version()
        if detected and _SUPPORTED_VERSION_RE.search(detected) is None and not options.allow_untested_cli:
            raise UnsupportedVersionError(
                f"Detected Antigravity CLI version '{detected}' is outside tested {SUPPORTED_AGY_VERSIONS}; "
                "re-run with --allow-untested-cli to write anyway."
            )

        primary_item = next((f for f in package.files if f.role == "native_primary"), None)
        if primary_item is None:
            raise CorruptSessionError("Native Antigravity bundle is missing its primary session.db.")

        target_session_id = choose_target_session_id(
            "antigravity", package.session_id, preserve=options.preserve_session_id
        )
        if options.preserve_session_id:
            self._refuse_stored_session(target_session_id)
        children = read_children(package.files, package.session_id)
        renamed_ids = name_family_anew(children, package.session_id, target_session_id)
        target_trajectory_id = str(uuid.uuid4())
        meta_json = _parse_summary_meta_file(package)
        git_branch = (
            str(meta_json["git_branch"]).strip()
            if isinstance(meta_json.get("git_branch"), str) and str(meta_json["git_branch"]).strip()
            else canonical_session.git_branch
        )
        created_ts = (
            str(meta_json["created_time"]).strip()
            if isinstance(meta_json.get("created_time"), str) and str(meta_json["created_time"]).strip()
            else canonical_session.started_at
        )
        modified_ts = (
            str(meta_json["last_modified_time"]).strip()
            if isinstance(meta_json.get("last_modified_time"), str) and str(meta_json["last_modified_time"]).strip()
            else (canonical_session.updated_at or created_ts)
        )
        title = (
            str(meta_json["title"]).strip()
            if isinstance(meta_json.get("title"), str) and str(meta_json["title"]).strip()
            else (canonical_session.title or f"Imported {target_session_id[:8]}")
        )
        preview = (
            str(meta_json["preview"]).strip()
            if isinstance(meta_json.get("preview"), str) and str(meta_json["preview"]).strip()
            else title
        )

        db_bytes, meta_blob, step_count, last_user_idx = _rewrite_antigravity_db(
            primary_item.data,
            target_session_id=target_session_id,
            target_trajectory_id=target_trajectory_id,
            effective_cwd=effective_cwd,
            git_branch=git_branch,
            created_ts=created_ts,
            renamed_ids=renamed_ids,
            max_bytes=self._config.max_source_bytes,
        )

        memories = (
            [ev for ev in canonical_session.events if isinstance(ev, MemorySnapshotEvent)]
            if options.sync_memories
            else []
        )
        sidecars: list[str] = []
        brain_root = self._cli_home / "brain" / target_session_id
        taken: set[str] = set()
        for item in package.files:
            if item.sidecar_kind != "brain_file" or not item.relpath:
                continue
            if not is_safe_relpath(item.relpath):
                raise CorruptSessionError(f"Unsafe Antigravity brain path in bundle: {item.relpath!r}")
            dest = brain_root / storable_relpath(item.relpath, taken)
            data = item.data
            if memories and item.relpath == IMPORTED_MEMORIES_FILE:
                data, memories = add_missing_memories(data, memories), []
            journal.write_bytes_exclusive(str(dest), data)
            sidecars.append(str(dest))

        if memories:
            sidecars.extend(
                write_brain_artifacts(
                    brain_home=self._cli_home,
                    target_session_id=target_session_id,
                    artifacts=[],
                    memories=memories,
                    sync_memories=True,
                    journal=journal,
                )
            )

        primary_path, db_sidecars = install_antigravity_database(
            antigravity_cli_home=self._cli_home,
            target_session_id=target_session_id,
            db_bytes=db_bytes,
            title=title,
            preview=preview,
            step_count=step_count,
            last_user_input_idx=last_user_idx,
            effective_cwd=effective_cwd,
            timestamp=modified_ts,
            journal=journal,
            trajectory_id=target_trajectory_id,
            meta_blob=meta_blob,
            created_timestamp=created_ts,
            git_branch=git_branch,
        )
        for child in children:
            sidecars.extend(self._install_child(child, renamed_ids, effective_cwd, journal))
        return WrittenTarget(
            target_harness="antigravity",
            target_session_id=target_session_id,
            primary_path=primary_path,
            sidecar_paths=(*db_sidecars, *sidecars),
            resume_command=f"agy --conversation {target_session_id}",
            renamed_ids=renamed_ids,
        )
