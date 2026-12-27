import json
import re
import shutil
import sqlite3
import subprocess
import uuid
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import (
    file_uri_to_path,
    find_program,
    paths_match,
    program_env,
    resolve_paths,
)
from rehitch.adapters.harnesses.antigravity.brain_io import write_brain_artifacts
from rehitch.adapters.harnesses.antigravity.db_installer import install_antigravity_database
from rehitch.adapters.harnesses.antigravity.domain_to_native import build_antigravity_db_bytes
from rehitch.adapters.harnesses.antigravity.native_to_domain import (
    _copy_sqlite_snapshot,
    _decode_trajectory_metadata,
    _jetski_session_root,
    _normalize_iso_timestamp,
    _open_sqlite_snapshot,
    read_antigravity_session,
)
from rehitch.core.config import RehitchConfig
from rehitch.core.json_text import load_json
from rehitch.domain.exceptions import (
    CorruptSessionError,
    SessionNotFoundError,
    UnsupportedVersionError,
)
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget
from rehitch.services.formatting import choose_title

SUPPORTED_AGY_VERSIONS: tuple[str, ...] = ("1.1.x", "1.4.x", "1.5.x", "1.6.x")
_SUPPORTED_VERSION_RE = re.compile(r"(?<!\d)1\.(?:1|4|5|6)\.\d+(?!\d)")


def _probe_agy_binary() -> str | None:
    binary = find_program("agy")
    if binary is None:
        return None
    try:
        proc = subprocess.run(  # noqa: S603  # user-configured harness binary executed without a shell
            [binary, "--version"],
            env=program_env(AGY_CLI_DISABLE_AUTO_UPDATE="true"),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            check=False,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip().splitlines()[0]
    return None


def _parse_first_workspace_uri(raw: object) -> str | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = load_json(raw)
    except json.JSONDecodeError:
        return None
    if isinstance(parsed, list):
        for item in parsed:
            if isinstance(item, str) and item.strip():
                return file_uri_to_path(item.strip())
    return None


def _summary_index(cli_home: Path) -> dict[str, tuple[str | None, str | None, str | None, bool, str | None]]:
    summary_db = cli_home / "conversation_summaries.db"
    if not summary_db.is_file() or summary_db.is_symlink():
        return {}
    index: dict[str, tuple[str | None, str | None, str | None, bool, str | None]] = {}
    try:
        tmp_dir, snapshot, _ = _copy_sqlite_snapshot(summary_db, 67_108_864)
    except CorruptSessionError:
        return {}
    try:
        with closing(_open_sqlite_snapshot(snapshot)) as conn:
            rows = conn.execute(
                "SELECT conversation_id, title, last_modified_time, parent_conversation_id, workspace_uris "
                "FROM conversation_summaries"
            ).fetchall()
            for r in rows:
                cid = str(r[0])
                title = str(r[1]).strip() if isinstance(r[1], str) and r[1].strip() else None
                mtime = _normalize_iso_timestamp(str(r[2])) if isinstance(r[2], str) and r[2].strip() else None
                parent = str(r[3]).strip() if isinstance(r[3], str) and r[3].strip() else None
                ws_cwd = _parse_first_workspace_uri(r[4])
                index[cid] = (title, mtime, ws_cwd, bool(parent), parent)
    except sqlite3.Error:
        return {}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return index


def _quick_db_descriptor(
    db_path: Path,
    summary_map: dict[str, tuple[str | None, str | None, str | None, bool, str | None]],
    max_source_bytes: int,
) -> SessionDescriptor | None:
    try:
        tmp_dir, snapshot, _ = _copy_sqlite_snapshot(db_path, max_source_bytes)
    except CorruptSessionError:
        return None
    try:
        with closing(_open_sqlite_snapshot(snapshot)) as conn:
            traj_rows = conn.execute(
                "SELECT cascade_id, trajectory_type, source FROM trajectory_meta"
            ).fetchall()
            meta_row = conn.execute(
                "SELECT data FROM trajectory_metadata_blob WHERE id = 'main'"
            ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if not traj_rows:
        return None
    main_rows = [r for r in traj_rows if r[1] == 4 and r[2] == 17]
    chosen = main_rows[0] if main_rows else traj_rows[0]
    session_id = str(chosen[0])
    cwd, started_at = _decode_trajectory_metadata(meta_row[0] if meta_row else None)
    try:
        stat = db_path.stat()
    except OSError:
        return None
    fallback_ts = datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    title, updated, summary_cwd, is_sub, parent_id = summary_map.get(
        session_id, (None, None, None, False, None)
    )
    return SessionDescriptor(
        session_id=session_id,
        harness="antigravity",
        source_path=str(db_path),
        cwd=cwd or summary_cwd,
        title=title,
        started_at=started_at,
        updated_at=updated or started_at or fallback_ts,
        byte_size=stat.st_size,
        is_subagent=is_sub,
        parent_session_id=parent_id,
    )


def _scan_jetski_meta(head_raw: bytes) -> dict[str, str | None]:
    meta: dict[str, str | None] = {
        "cwd": None,
        "title": None,
        "model": None,
        "started_at": None,
        "updated_at": None,
    }
    for raw_line in head_raw.decode("utf-8", errors="replace").split("\n"):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            rec = load_json(stripped)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        _absorb_jetski_meta_record(rec, meta)
    return meta


def _absorb_jetski_meta_record(rec: dict[str, object], meta: dict[str, str | None]) -> None:
    for field_name in ("cwd", "title"):
        val = rec.get(field_name)
        if isinstance(val, str) and val.strip():
            meta[field_name] = val.strip()
    model_val = rec.get("model")
    if meta["model"] is None and isinstance(model_val, str) and model_val.strip():
        meta["model"] = model_val.strip()
    ts_val = rec.get("timestamp")
    if isinstance(ts_val, str) and ts_val.strip():
        norm_ts = _normalize_iso_timestamp(ts_val)
        meta["started_at"] = meta["started_at"] or norm_ts
        meta["updated_at"] = norm_ts or meta["updated_at"]


def _quick_jetski_descriptor(transcript_path: Path, max_scan_bytes: int = 262_144) -> SessionDescriptor | None:
    if not transcript_path.is_file() or transcript_path.is_symlink():
        return None
    try:
        stat = transcript_path.stat()
        with transcript_path.open("rb") as handle:
            head_raw = handle.read(max_scan_bytes)
    except OSError:
        return None

    session_id, _ = _jetski_session_root(transcript_path)
    meta = _scan_jetski_meta(head_raw)
    fallback_ts = datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return SessionDescriptor(
        session_id=session_id,
        harness="antigravity",
        source_path=str(transcript_path),
        cwd=meta["cwd"],
        title=meta["title"],
        primary_model=meta["model"],
        started_at=meta["started_at"],
        updated_at=meta["updated_at"] or fallback_ts,
        byte_size=stat.st_size,
        is_subagent=False,
    )


def _timestamp_epoch(raw: str | None) -> float:
    if not raw:
        return -1.0
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.timestamp()
    except ValueError:
        return -1.0


class AntigravityAdapter(IHarnessAdapter):

    """

    Bidirectional harness adapter for Google Antigravity CLI `.db` trajectories and brain stores.


    Usage
    -----
    Point at the Antigravity CLI and brain directories (or omit for host defaults)
    and call `list_sessions`, `read_session`, or `write_session`.
    ```python
    from rehitch.adapters.harnesses.antigravity import AntigravityAdapter

    adapter = AntigravityAdapter()
    sessions = adapter.list_sessions()
    ```

    """

    def __init__(
        self,
        antigravity_cli_home: Path | None = None,
        antigravity_home: Path | None = None,
        config: RehitchConfig | None = None,
        cli_version_probe: Callable[[], str | None] | None = None,
    ) -> None:

        """

        Configure Antigravity CLI and app roots along with optional version probing.


        Parameters
        ----------
        antigravity_cli_home : Path | None
            Explicit CLI store directory (`~/.gemini/antigravity-cli`); resolves dynamically when omitted.
        antigravity_home : Path | None
            Explicit brain/knowledge directory (`~/.gemini/antigravity`); resolves dynamically when omitted.
        config : RehitchConfig | None
            Runtime file bounds and token budget settings.
        cli_version_probe : Callable[[], str | None] | None
            Optional callable returning detected `agy --version` output for deterministic testing.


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

    def _cli_root(self) -> Path:
        return self._cli_home if self._cli_home is not None else resolve_paths().antigravity_cli_home

    def _app_root(self) -> Path:
        return self._app_home if self._app_home is not None else resolve_paths().antigravity_home

    def _brain_roots(self) -> list[Path]:
        primary = self._app_root()
        roots = [primary]
        sibling_jetski = primary.parent / "jetski"
        sibling_agy = primary.parent / "antigravity"
        for extra in (sibling_jetski, sibling_agy):
            if extra not in roots and extra.is_dir():
                roots.append(extra)
        return roots

    def _probe_version(self) -> str | None:
        if self._version_probe is not None:
            return self._version_probe()
        return _probe_agy_binary()

    def harness_id(self) -> HarnessId:

        """

        Return `"antigravity"` as this adapter's canonical identifier.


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

    def detect_installation(self) -> tuple[bool, str]:

        """

        Check whether `agy` CLI or Antigravity local conversation/brain directories exist.


        Parameters
        ----------
        None.


        Returns
        -------
        status : tuple[bool, str]
            Availability flag and CLI version string or local store note.


        Raises
        ------
        None.

        """

        version = self._probe_version()
        if version:
            return True, version
        cli_root = self._cli_root()
        has_brain = any((root / "brain").is_dir() for root in self._brain_roots())
        if (cli_root / "conversations").is_dir() or has_brain or cli_root.is_dir():
            return True, "local store present"
        return False, "not installed"

    def default_token_budget(self) -> int:

        """

        Return the configured default context budget for Antigravity transfers.


        Parameters
        ----------
        None.


        Returns
        -------
        tokens : int
            Configured token budget.


        Raises
        ------
        None.

        """

        return self._config.budget_for("antigravity")

    def _collect_jetski_descriptors(
        self,
        seen_ids: set[str],
        cwd_filter: str | None,
    ) -> list[SessionDescriptor]:
        found: list[SessionDescriptor] = []
        for app_root in self._brain_roots():
            brain_dir = app_root / "brain"
            if not brain_dir.is_dir():
                continue
            for transcript in sorted(brain_dir.rglob("transcript.jsonl")):
                if ".system_generated" not in transcript.parts:
                    continue
                jdesc = _quick_jetski_descriptor(transcript)
                if jdesc is None or jdesc.session_id in seen_ids:
                    continue
                if cwd_filter is not None and not paths_match(jdesc.cwd, cwd_filter):
                    continue
                found.append(jdesc)
                seen_ids.add(jdesc.session_id)
        return found

    def list_sessions(self, cwd_filter: str | None = None) -> list[SessionDescriptor]:

        """

        Enumerate Antigravity CLI SQLite conversations and Jetski brain transcripts.


        Parameters
        ----------
        cwd_filter : str | None
            Optional workspace directory restriction.


        Returns
        -------
        descriptors : list[SessionDescriptor]
            Sorted session metadata descriptors ordered newest first.


        Raises
        ------
        None.

        """

        cli_root = self._cli_root()
        descriptors: list[SessionDescriptor] = []
        seen_ids: set[str] = set()
        summary_map = _summary_index(cli_root)

        conv_dir = cli_root / "conversations"
        if conv_dir.is_dir():
            for db_file in sorted(conv_dir.glob("*.db")):
                desc = _quick_db_descriptor(db_file, summary_map, self._config.max_source_bytes)
                if desc is None:
                    continue
                if cwd_filter is not None and not paths_match(desc.cwd, cwd_filter):
                    continue
                descriptors.append(desc)
                seen_ids.add(desc.session_id)

        descriptors.extend(self._collect_jetski_descriptors(seen_ids, cwd_filter))
        descriptors.sort(key=lambda d: _timestamp_epoch(d.updated_at), reverse=True)
        return descriptors

    def owns_path(self, path: str) -> bool:

        """

        Determine whether `path` is an Antigravity SQLite `.db` or Jetski `transcript.jsonl`.


        Parameters
        ----------
        path : str
            Filesystem path inspected during source harness resolution.


        Returns
        -------
        owned : bool
            `True` when `path` belongs to Antigravity local storage.


        Raises
        ------
        None.

        """

        p = Path(path)
        if not p.is_file():
            return False
        if p.name == "conversation_summaries.db":
            return False
        if p.name == "transcript.jsonl" and ".system_generated" in p.parts:
            return True
        if p.suffix == ".db":
            try:
                resolved = p.resolve()
                conv_dir = (self._cli_root() / "conversations").resolve()
                if resolved.parent == conv_dir:
                    return True
            except OSError:
                pass
            return p.parent.name == "conversations"
        return False

    def read_session(self, path_or_id: str) -> CanonicalSession:

        """

        Parse an Antigravity `.db` conversation or Jetski transcript into a `CanonicalSession`.


        Parameters
        ----------
        path_or_id : str
            Explicit session file path or matching conversation/brain identifier.


        Returns
        -------
        CanonicalSession
            Complete canonical session with stripped signatures, artifacts, and knowledge memories.


        Raises
        ------
        SessionNotFoundError
            When no matching conversation file or identifier exists locally.

        """

        candidate = Path(path_or_id)
        if not candidate.is_file():
            all_descs = self.list_sessions()
            exact = [d for d in all_descs if d.session_id == path_or_id]
            matched = exact[0] if exact else next(
                (d for d in all_descs if d.session_id.startswith(path_or_id)),
                None,
            )
            if matched is not None:
                candidate = Path(matched.source_path)
        if not candidate.is_file():
            raise SessionNotFoundError(f"Antigravity session not found: {path_or_id}")

        return read_antigravity_session(
            session_path=candidate,
            antigravity_cli_home=self._cli_root(),
            antigravity_home=self._app_root(),
            max_source_bytes=self._config.max_source_bytes,
            max_record_bytes=self._config.max_record_bytes,
            max_records=self._config.max_records,
        )

    def write_session(
        self,
        session: CanonicalSession,
        origin: OriginStamp,
        options: TransferOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:

        """

        Serialize and atomically install a canonical session into Antigravity SQLite and brain stores.


        Parameters
        ----------
        session : CanonicalSession
            Window-fitted canonical timeline ready for serialization.
        origin : OriginStamp
            Current hop origin provenance header.
        options : TransferOptions
            Transfer flags governing CWD override, memory sync, and CLI version guard.
        journal : ITransactionJournal
            Transactional filesystem journal managing rollback and backups.


        Returns
        -------
        WrittenTarget
            Installed conversation DB path, updated caches, sidecars, and `agy` resume command.


        Raises
        ------
        UnsupportedVersionError
            When a detected `agy` CLI version is untested and `options.allow_untested_cli` is `False`.

        """

        detected = self._probe_version()
        if detected and _SUPPORTED_VERSION_RE.search(detected) is None and not options.allow_untested_cli:
            raise UnsupportedVersionError(
                f"Detected Antigravity CLI version '{detected}' is outside tested {SUPPORTED_AGY_VERSIONS}; "
                "re-run with --allow-untested-cli to write anyway."
            )

        target_session_id = str(uuid.uuid4())
        effective_cwd = options.cwd_override or session.cwd or str(Path.cwd())
        if effective_cwd[:7].lower() == "file://":
            effective_cwd = file_uri_to_path(effective_cwd)

        attachments_dir = self._cli_root() / "brain" / target_session_id / "attachments"
        built = build_antigravity_db_bytes(
            session=session,
            origin=origin,
            target_session_id=target_session_id,
            effective_cwd=effective_cwd,
            attachments_dir=attachments_dir,
        )
        title = choose_title(session, origin.source_harness)
        brain_sidecars = write_brain_artifacts(
            brain_home=self._cli_root(),
            target_session_id=target_session_id,
            artifacts=built.artifacts,
            memories=built.memories,
            sync_memories=options.sync_memories,
            journal=journal,
            attachments=built.attachments,
        )
        primary_path, db_sidecars = install_antigravity_database(
            antigravity_cli_home=self._cli_root(),
            target_session_id=target_session_id,
            db_bytes=built.db_bytes,
            title=title,
            preview=built.preview,
            step_count=built.step_count,
            last_user_input_idx=built.last_user_idx,
            effective_cwd=effective_cwd,
            timestamp=session.updated_at or session.started_at,
            journal=journal,
            trajectory_id=built.trajectory_id,
            meta_blob=built.meta_blob,
            created_timestamp=session.started_at,
            git_branch=session.git_branch,
        )
        return WrittenTarget(
            target_harness="antigravity",
            target_session_id=target_session_id,
            primary_path=primary_path,
            sidecar_paths=(*db_sidecars, *brain_sidecars),
            resume_command=self.resume_command(target_session_id, effective_cwd),
        )

    def resume_command(self, target_session_id: str, cwd: str | None) -> str:

        """

        Render the exact `agy` command required to resume `target_session_id`.


        Parameters
        ----------
        target_session_id : str
            Installed Antigravity conversation UUID.
        cwd : str | None
            Workspace directory stored with the trajectory.


        Returns
        -------
        command : str
            Exact shell command resuming the target conversation.


        Raises
        ------
        None.

        """

        _ = cwd
        return f"agy --conversation {target_session_id}"
