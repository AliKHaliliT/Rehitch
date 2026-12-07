import json
import shutil
import subprocess
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import resolve_paths
from rehitch.adapters.harnesses.codex.domain_to_native import write_codex_session
from rehitch.adapters.harnesses.codex.native_to_domain import read_codex_session
from rehitch.core.config import RehitchConfig
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget


def _step_codex_descriptor(
    rec: Mapping[str, object],
    meta: dict[str, object],
) -> None:
    ts = rec.get("timestamp")
    if isinstance(ts, str):
        meta["started_at"] = meta["started_at"] or ts
        meta["updated_at"] = ts
    rtype = rec.get("type")
    payload = rec.get("payload")
    if not isinstance(payload, Mapping):
        return
    if rtype == "session_meta":
        meta["session_id"] = str(payload.get("session_id") or payload.get("id") or meta["session_id"])
        if isinstance(payload.get("cwd"), str):
            meta["cwd"] = str(payload["cwd"])
        if payload.get("thread_source") == "subagent":
            meta["is_subagent"] = True
    elif rtype == "turn_context" and meta["model"] is None and isinstance(payload.get("model"), str):
        meta["model"] = str(payload["model"])
    elif rtype == "event_msg" and payload.get("type") == "thread_name_updated":
        t_val = payload.get("thread_name")
        if isinstance(t_val, str) and t_val.strip():
            meta["title"] = t_val.strip()


def _quick_codex_descriptor(path: Path) -> SessionDescriptor | None:
    meta: dict[str, object] = {
        "session_id": path.stem.split("-")[-1] if "-" in path.stem else path.stem,
        "cwd": None,
        "title": None,
        "model": None,
        "started_at": None,
        "updated_at": None,
        "is_subagent": False,
    }
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, Mapping):
            _step_codex_descriptor(rec, meta)

    stat = path.stat()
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
    )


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

        binary = shutil.which("codex")
        if binary is not None:
            proc = subprocess.run(  # noqa: S603  # user-configured harness binary executed without a shell
                [binary, "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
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
                desc = _quick_codex_descriptor(rollout)
                if desc is None:
                    continue
                if cwd_filter is not None and desc.cwd != cwd_filter:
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
        if candidate.suffix != ".jsonl" or not candidate.is_file():
            return False
        if candidate.name.startswith("rollout-"):
            return True
        try:
            first_line = candidate.read_text(encoding="utf-8", errors="replace").splitlines()[0]
        except (OSError, IndexError):
            return False
        return '"session_meta"' in first_line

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
        None.

        """

        path = Path(path_or_id)
        if not path.exists():
            for desc in self.list_sessions():
                if desc.session_id == path_or_id or desc.session_id.startswith(path_or_id):
                    path = Path(desc.source_path)
                    break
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
