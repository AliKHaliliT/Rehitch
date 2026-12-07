import os
import shutil
import sqlite3
import subprocess
import uuid
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import file_uri_to_path, resolve_paths
from rehitch.adapters.harnesses.antigravity.brain_io import write_brain_artifacts
from rehitch.adapters.harnesses.antigravity.db_installer import install_antigravity_database
from rehitch.adapters.harnesses.antigravity.domain_to_native import build_antigravity_db_bytes
from rehitch.adapters.harnesses.antigravity.native_to_domain import (
    _copy_sqlite_snapshot,
    _decode_trajectory_metadata,
    read_antigravity_session,
)
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError, UnsupportedVersionError
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget

SUPPORTED_AGY_VERSIONS: tuple[str, ...] = ("1.1.16", "1.4.12")


def _probe_agy_binary() -> str | None:
    binary = shutil.which("agy")
    if binary is None:
        return None
    env = {**os.environ, "AGY_CLI_DISABLE_AUTO_UPDATE": "1"}
    proc = subprocess.run(  # noqa: S603  # user-configured harness binary executed without a shell
        [binary, "--version"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip().splitlines()[0]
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
        with closing(sqlite3.connect(str(snapshot), timeout=5)) as conn:
            rows = conn.execute(
                "SELECT conversation_id, title, last_modified_time, parent_conversation_id, workspace_uris "
                "FROM conversation_summaries"
            ).fetchall()
            for r in rows:
                cid = str(r[0])
                title = str(r[1]).strip() if isinstance(r[1], str) and r[1].strip() else None
                mtime = str(r[2]).strip() if isinstance(r[2], str) and r[2].strip() else None
                parent = str(r[3]).strip() if isinstance(r[3], str) and r[3].strip() else None
                index[cid] = (title, mtime, None, bool(parent), parent)
    except sqlite3.Error:
        return {}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    return index


def _quick_db_descriptor(
    db_path: Path,
    summary_map: dict[str, tuple[str | None, str | None, str | None, bool, str | None]],
) -> SessionDescriptor | None:
    try:
        tmp_dir, snapshot, _ = _copy_sqlite_snapshot(db_path, 268_435_456)
    except CorruptSessionError:
        return None
    try:
        with closing(sqlite3.connect(str(snapshot), timeout=5)) as conn:
            traj = conn.execute("SELECT cascade_id FROM trajectory_meta").fetchone()
            meta_row = conn.execute(
                "SELECT data FROM trajectory_metadata_blob WHERE id = 'main'"
            ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if not traj:
        return None
    session_id = str(traj[0])
    cwd, started_at = _decode_trajectory_metadata(meta_row[0] if meta_row else None)
    stat = db_path.stat()
    fallback_ts = datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat().replace("+00:00", "Z")
    title, updated, _, is_sub, parent_id = summary_map.get(session_id, (None, None, None, False, None))
    return SessionDescriptor(
        session_id=session_id,
        harness="antigravity",
        source_path=str(db_path),
        cwd=cwd,
        title=title,
        started_at=started_at,
        updated_at=updated or started_at or fallback_ts,
        byte_size=stat.st_size,
        is_subagent=is_sub,
        parent_session_id=parent_id,
    )


def _quick_jetski_descriptor(transcript_path: Path) -> SessionDescriptor | None:
    if not transcript_path.is_file():
        return None
    stat = transcript_path.stat()
    session_id = transcript_path.parent.parent.parent.name
    updated = datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat().replace("+00:00", "Z")
    return SessionDescriptor(
        session_id=session_id,
        harness="antigravity",
        source_path=str(transcript_path),
        updated_at=updated,
        byte_size=stat.st_size,
        is_subagent=False,
    )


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
        app_root = self._app_root()
        if (cli_root / "conversations").is_dir() or (app_root / "brain").is_dir() or cli_root.is_dir():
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
        app_root = self._app_root()
        descriptors: list[SessionDescriptor] = []
        seen_ids: set[str] = set()
        summary_map = _summary_index(cli_root)

        conv_dir = cli_root / "conversations"
        if conv_dir.is_dir():
            for db_file in sorted(conv_dir.glob("*.db")):
                desc = _quick_db_descriptor(db_file, summary_map)
                if desc is None:
                    continue
                if cwd_filter and desc.cwd != cwd_filter:
                    continue
                descriptors.append(desc)
                seen_ids.add(desc.session_id)

        brain_dir = app_root / "brain"
        if brain_dir.is_dir():
            for child in sorted(brain_dir.iterdir(), key=lambda p: p.name):
                if child.name in seen_ids:
                    continue
                transcript = child / ".system_generated" / "logs" / "transcript.jsonl"
                jdesc = _quick_jetski_descriptor(transcript)
                if jdesc is not None and not cwd_filter:
                    descriptors.append(jdesc)

        descriptors.sort(key=lambda d: d.updated_at or "", reverse=True)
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
        if p.suffix == ".db" and p.parent.name == "conversations":
            return True
        if p.name == "transcript.jsonl" and ".system_generated" in p.parts:
            return True
        return str(self._cli_root()) in str(p) and p.suffix == ".db"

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
        CorruptSessionError
            When the target conversation cannot be located or parsed safely.

        """

        candidate = Path(path_or_id)
        if not candidate.is_file():
            for desc in self.list_sessions():
                if desc.session_id == path_or_id or desc.session_id.startswith(path_or_id):
                    candidate = Path(desc.source_path)
                    break
        if not candidate.is_file():
            raise CorruptSessionError(f"Antigravity session not found: {path_or_id}")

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
        if detected and not any(ver in detected for ver in SUPPORTED_AGY_VERSIONS) and not options.allow_untested_cli:
            raise UnsupportedVersionError(
                f"Detected Antigravity CLI version '{detected}' is outside tested {SUPPORTED_AGY_VERSIONS}; "
                "re-run with --allow-untested-cli to write anyway."
            )

        target_session_id = str(uuid.uuid4())
        effective_cwd = options.cwd_override or session.cwd or str(Path.cwd())
        if effective_cwd.startswith("file://"):
            effective_cwd = file_uri_to_path(effective_cwd)

        db_bytes, step_count, last_user_idx, preview, memories, artifacts = build_antigravity_db_bytes(
            session=session,
            origin=origin,
            target_session_id=target_session_id,
            effective_cwd=effective_cwd,
        )
        title = session.title or f"Rehitch from {origin.source_harness}"
        primary_path, db_sidecars = install_antigravity_database(
            antigravity_cli_home=self._cli_root(),
            target_session_id=target_session_id,
            db_bytes=db_bytes,
            title=title,
            preview=preview,
            step_count=step_count,
            last_user_input_idx=last_user_idx,
            effective_cwd=effective_cwd,
            timestamp=session.updated_at or session.started_at,
            journal=journal,
        )
        brain_sidecars = write_brain_artifacts(
            antigravity_home=self._app_root(),
            target_session_id=target_session_id,
            artifacts=artifacts,
            memories=memories,
            sync_memories=options.sync_memories,
            journal=journal,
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
