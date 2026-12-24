import json
import re
import subprocess
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import (
    MAX_SOURCE_BYTES,
    find_program,
    paths_match,
    program_env,
    resolve_paths,
)
from rehitch.adapters.harnesses.codex.domain_to_native import write_codex_session
from rehitch.adapters.harnesses.codex.native_to_domain import read_codex_session
from rehitch.core.config import RehitchConfig
from rehitch.core.json_text import load_json
from rehitch.domain.exceptions import SessionNotFoundError
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget

_UUID_SUFFIX_RE = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})$")


def _extract_stem_uuid(stem: str) -> str:
    match = _UUID_SUFFIX_RE.search(stem)
    return match.group(1).lower() if match is not None else stem


def _apply_session_meta(payload: Mapping[str, object], meta: dict[str, object]) -> None:
    sid = payload.get("session_id") or payload.get("id")
    if isinstance(sid, str) and sid.strip():
        meta["session_id"] = sid.strip()
    cwd_val = payload.get("cwd")
    if isinstance(cwd_val, str) and cwd_val.strip():
        meta["cwd"] = cwd_val.strip()
    parent_id = payload.get("parent_session_id") or payload.get("parent_thread_id")
    if payload.get("thread_source") == "subagent":
        meta["is_subagent"] = True
    raw_source = payload.get("source")
    if isinstance(raw_source, Mapping) and "subagent" in raw_source:
        meta["is_subagent"] = True
        sub_obj = raw_source.get("subagent")
        if isinstance(sub_obj, Mapping):
            spawn = sub_obj.get("thread_spawn")
            if isinstance(spawn, Mapping):
                parent_id = parent_id or spawn.get("parent_thread_id") or spawn.get("parent_session_id")
    if isinstance(parent_id, str) and parent_id.strip():
        meta["parent_session_id"] = parent_id.strip()


def _apply_codex_event_meta(payload: Mapping[str, object], meta: dict[str, object]) -> None:
    ptype = payload.get("type")
    if ptype == "thread_name_updated":
        t_val = payload.get("thread_name")
        if isinstance(t_val, str) and t_val.strip():
            meta["title"] = t_val.strip()
    elif ptype == "task_started" and meta["model"] is None:
        m = payload.get("model")
        if isinstance(m, str) and m.strip():
            meta["model"] = m.strip()


def _step_codex_descriptor(
    rec: Mapping[str, object],
    meta: dict[str, object],
) -> None:
    ts = rec.get("timestamp")
    if isinstance(ts, str) and ts.strip():
        meta["started_at"] = meta["started_at"] or ts.strip()
        meta["updated_at"] = ts.strip()
    rtype = rec.get("type")
    payload = rec.get("payload")
    if not isinstance(payload, Mapping):
        return
    if rtype == "session_meta":
        _apply_session_meta(payload, meta)
    elif rtype == "turn_context" and meta["model"] is None:
        m = payload.get("model")
        if isinstance(m, str) and m.strip():
            meta["model"] = m.strip()
    elif rtype == "event_msg":
        _apply_codex_event_meta(payload, meta)


def _quick_codex_descriptor(path: Path, max_source_bytes: int = MAX_SOURCE_BYTES) -> SessionDescriptor | None:
    try:
        if path.is_symlink():
            return None
        stat = path.stat()
    except OSError:
        return None
    if stat.st_size > max_source_bytes:
        return None
    meta: dict[str, object] = {
        "session_id": _extract_stem_uuid(path.stem),
        "cwd": None,
        "title": None,
        "model": None,
        "started_at": None,
        "updated_at": None,
        "is_subagent": False,
        "parent_session_id": None,
    }
    try:
        with path.open("rb") as handle:
            for raw_line in handle:
                text_line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if not text_line.strip():
                    continue
                try:
                    rec = load_json(text_line.lstrip("\ufeff"))
                except json.JSONDecodeError:
                    continue
                if isinstance(rec, Mapping):
                    _step_codex_descriptor(rec, meta)
    except OSError:
        return None

    raw_updated = meta["updated_at"]
    updated_at = (
        str(raw_updated)
        if isinstance(raw_updated, str)
        else datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat().replace("+00:00", "Z")
    )
    return SessionDescriptor(
        session_id=str(meta["session_id"]),
        harness="codex",
        source_path=str(path),
        cwd=str(meta["cwd"]) if isinstance(meta["cwd"], str) else None,
        title=str(meta["title"]) if isinstance(meta["title"], str) else None,
        primary_model=str(meta["model"]) if isinstance(meta["model"], str) else None,
        started_at=str(meta["started_at"]) if isinstance(meta["started_at"], str) else None,
        updated_at=updated_at,
        byte_size=stat.st_size,
        is_subagent=bool(meta["is_subagent"]),
        parent_session_id=str(meta["parent_session_id"]) if isinstance(meta["parent_session_id"], str) else None,
    )


def _first_line_is_codex_meta(candidate: Path) -> bool:
    try:
        with candidate.open("rb") as handle:
            head = handle.read(65_536).decode("utf-8", errors="replace")
    except OSError:
        return False
    for raw_line in head.split("\n"):
        line = raw_line.rstrip("\r").strip().lstrip("\ufeff")
        if not line:
            continue
        try:
            obj = load_json(line)
        except json.JSONDecodeError:
            return False
        return isinstance(obj, Mapping) and obj.get("type") == "session_meta"
    return False


class CodexAdapter(IHarnessAdapter):

    """

    Bidirectional harness adapter reading and writing OpenAI Codex rollout sessions.


    Usage
    -----
    Point at a Codex home directory (or omit to resolve the host default) and call
    `list_sessions`, `read_session`, or `write_session`.
    ```python
    from rehitch.adapters.harnesses.codex import CodexAdapter

    adapter = CodexAdapter()
    sessions = adapter.list_sessions()
    ```

    """

    def __init__(self, codex_home: Path | None = None, config: RehitchConfig | None = None) -> None:

        """

        Configure Codex rollout directory and parsing limits.


        Parameters
        ----------
        codex_home : Path | None
            Explicit Codex root (`~/.codex`); resolves dynamically when omitted.
        config : RehitchConfig | None
            Runtime bounds and default token budgets.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._codex_home = codex_home
        self._config = config or RehitchConfig()

    def _root(self) -> Path:
        return self._codex_home if self._codex_home is not None else resolve_paths().codex_home

    def harness_id(self) -> HarnessId:

        """

        Return `"codex"` as this adapter's canonical identifier.


        Parameters
        ----------
        None.


        Returns
        -------
        HarnessId
            Literal `"codex"`.


        Raises
        ------
        None.

        """

        return "codex"

    def detect_installation(self) -> tuple[bool, str]:

        """

        Check whether Codex CLI or local rollout directories exist on disk.


        Parameters
        ----------
        None.


        Returns
        -------
        status : tuple[bool, str]
            Availability boolean and version string or store note.


        Raises
        ------
        None.

        """

        binary = find_program("codex")
        if binary is not None:
            try:
                proc = subprocess.run(  # noqa: S603  # user-configured harness binary executed without a shell
                    [binary, "--version"],
                    env=program_env(),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    shell=False,
                    check=False,
                    timeout=5,
                )
            except (OSError, subprocess.TimeoutExpired):
                proc = None
            if proc is not None and proc.returncode == 0 and proc.stdout.strip():
                return True, proc.stdout.strip().splitlines()[0]
        root = self._root()
        if (root / "sessions").is_dir() or root.is_dir():
            return True, "local store present"
        return False, "not installed"

    def default_token_budget(self) -> int:

        """

        Return the configured default token budget for Codex transfers.


        Parameters
        ----------
        None.


        Returns
        -------
        budget : int
            Token budget from `RehitchConfig`.


        Raises
        ------
        None.

        """

        return self._config.budget_for("codex")

    def list_sessions(self, cwd_filter: str | None = None) -> list[SessionDescriptor]:

        """

        Enumerate Codex rollout transcripts across `sessions/` and `archived_sessions/`.


        Parameters
        ----------
        cwd_filter : str | None
            Optional working directory filter narrowing results.


        Returns
        -------
        descriptors : list[SessionDescriptor]
            Sorted session metadata entries with subagent rollouts flagged cleanly.


        Raises
        ------
        None.

        """

        root = self._root()
        found: list[SessionDescriptor] = []
        for sub in ("sessions", "archived_sessions"):
            base = root / sub
            if not base.is_dir():
                continue
            for rollout in sorted(base.rglob("rollout-*.jsonl")):
                desc = _quick_codex_descriptor(rollout, self._config.max_source_bytes)
                if desc is None:
                    continue
                if cwd_filter is not None and not paths_match(desc.cwd, cwd_filter):
                    continue
                found.append(desc)
        found.sort(key=lambda d: d.updated_at or "", reverse=True)
        return found

    def owns_path(self, path: str) -> bool:

        """

        Determine whether `path` is a Codex rollout JSONL file.


        Parameters
        ----------
        path : str
            Filesystem path tested for Codex rollout structure.


        Returns
        -------
        owned : bool
            True when `path` is a Codex rollout file.


        Raises
        ------
        None.

        """

        candidate = Path(path)
        if candidate.suffix != ".jsonl" or not candidate.is_file() or candidate.is_symlink():
            return False
        if _first_line_is_codex_meta(candidate):
            return True
        if candidate.name.startswith("rollout-"):
            try:
                root_resolved = self._root().resolve()
                return candidate.resolve().is_relative_to(root_resolved)
            except OSError:
                return False
        return False

    def read_session(self, path_or_id: str) -> CanonicalSession:

        """

        Read one Codex rollout file by path or identifier.


        Parameters
        ----------
        path_or_id : str
            Filesystem path or discoverable session identifier.


        Returns
        -------
        CanonicalSession
            Canonical timeline parsed from Codex records and sidecars.


        Raises
        ------
        SessionNotFoundError
            When `path_or_id` matches neither an existing file nor a discovered Codex session ID.

        """

        path = Path(path_or_id)
        if not path.is_file():
            descs = self.list_sessions()
            exact = [d for d in descs if d.session_id == path_or_id]
            matched = exact[0] if exact else next(
                (d for d in descs if d.session_id.startswith(path_or_id)),
                None,
            )
            if matched is None:
                raise SessionNotFoundError(f"Codex session not found: {path_or_id}")
            path = Path(matched.source_path)
        return read_codex_session(
            path,
            codex_home=self._root(),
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

        Write a canonical timeline to Codex native rollout storage via `journal`.


        Parameters
        ----------
        session : CanonicalSession
            Window-fitted timeline ready for Codex serialization.
        origin : OriginStamp
            Provenance stamp attached to the first prompt.
        options : TransferOptions
            Transfer flags including `cwd_override` and `sync_memories`.
        journal : ITransactionJournal
            Transaction journal registering created rollout files and backups.


        Returns
        -------
        WrittenTarget
            Created rollout path, sidecars, and `codex resume` command.


        Raises
        ------
        None.

        """

        return write_codex_session(
            session,
            origin=origin,
            options=options,
            codex_home=self._root(),
            journal=journal,
        )

    def resume_command(self, target_session_id: str, cwd: str | None) -> str:

        """

        Return the CLI command resuming `target_session_id` in Codex.


        Parameters
        ----------
        target_session_id : str
            Target Codex session UUID.
        cwd : str | None
            Workspace directory (unused in Codex UUID resume).


        Returns
        -------
        command : str
            Shell command resuming the Codex rollout.


        Raises
        ------
        None.

        """

        del cwd
        return f"codex resume {target_session_id}"
