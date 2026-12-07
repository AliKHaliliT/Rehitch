import json
import shutil
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import resolve_paths
from rehitch.adapters.harnesses.claude.domain_to_native import write_claude_session
from rehitch.adapters.harnesses.claude.native_to_domain import read_claude_session
from rehitch.core.config import RehitchConfig
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget


def _is_uuid_stem(stem: str) -> bool:
    try:
        parsed = uuid.UUID(stem)
    except ValueError:
        return False
    return str(parsed) == stem.lower()


def _accumulate_descriptor_fields(
    rec: dict[str, object],
    meta: dict[str, str | None],
) -> None:
    if isinstance(rec.get("sessionId"), str):
        meta["session_id"] = str(rec["sessionId"])
    if isinstance(rec.get("cwd"), str):
        meta["cwd"] = str(rec["cwd"])
    if rec.get("type") in {"custom-title", "ai-title"}:
        t_val = rec.get("customTitle") or rec.get("aiTitle")
        if isinstance(t_val, str) and t_val.strip():
            meta["title"] = t_val.strip()
    msg = rec.get("message")
    if meta["model"] is None and isinstance(msg, dict) and isinstance(msg.get("model"), str):
        candidate = str(msg["model"])
        if not candidate.startswith("<"):
            meta["model"] = candidate
    ts = rec.get("timestamp")
    if isinstance(ts, str):
        meta["started_at"] = meta["started_at"] or ts
        meta["updated_at"] = ts


def _quick_descriptor(path: Path) -> SessionDescriptor | None:
    meta: dict[str, str | None] = {
        "session_id": path.stem,
        "cwd": None,
        "title": None,
        "model": None,
        "started_at": None,
        "updated_at": None,
    }
    try:
        raw_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in raw_lines:
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(rec, dict):
            _accumulate_descriptor_fields(rec, meta)

    stat = path.stat()
    updated_at = meta["updated_at"] or datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat().replace("+00:00", "Z")
    return SessionDescriptor(
        session_id=meta["session_id"] or path.stem,
        harness="claude",
        source_path=str(path),
        cwd=meta["cwd"],
        title=meta["title"],
        primary_model=meta["model"],
        started_at=meta["started_at"],
        updated_at=updated_at,
        byte_size=stat.st_size,
        is_subagent=False,
    )


class ClaudeAdapter(IHarnessAdapter):

    """

    Bidirectional harness adapter reading and writing local Claude Code project transcripts.


    Usage
    -----
    Point at a Claude configuration directory (or omit to resolve the host default)
    and call `list_sessions`, `read_session`, or `write_session`.
    ```python
    from rehitch.adapters.harnesses.claude import ClaudeAdapter

    adapter = ClaudeAdapter()
    sessions = adapter.list_sessions()
    ```

    """

    def __init__(self, claude_home: Path | None = None, config: RehitchConfig | None = None) -> None:

        """

        Configure Claude store location and size bounds.


        Parameters
        ----------
        claude_home : Path | None
            Explicit Claude configuration root; defaults to `resolve_paths().claude_home` on calls.
        config : RehitchConfig | None
            Runtime bounds and default token budgets.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._claude_home = claude_home
        self._config = config or RehitchConfig()

    def _root(self) -> Path:
        return self._claude_home if self._claude_home is not None else resolve_paths().claude_home

    def harness_id(self) -> HarnessId:

        """

        Return `"claude"` as this adapter's canonical identifier.


        Parameters
        ----------
        None.


        Returns
        -------
        HarnessId
            Literal `"claude"`.


        Raises
        ------
        None.

        """

        return "claude"

    def detect_installation(self) -> tuple[bool, str]:

        """

        Check whether Claude Code CLI or local storage directory is installed on this host.


        Parameters
        ----------
        None.


        Returns
        -------
        status : tuple[bool, str]
            Availability flag and detected version or local store note.


        Raises
        ------
        None.

        """

        binary = shutil.which("claude")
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
        if (root / "projects").is_dir() or root.is_dir():
            return True, "local store present"
        return False, "not installed"

    def default_token_budget(self) -> int:

        """

        Return the configured default context budget for Claude Code transfers.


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

        return self._config.budget_for("claude")

    def list_sessions(self, cwd_filter: str | None = None) -> list[SessionDescriptor]:

        """

        Enumerate top-level Claude session transcripts sorted newest first.


        Parameters
        ----------
        cwd_filter : str | None
            Optional working directory filter narrowing results.


        Returns
        -------
        descriptors : list[SessionDescriptor]
            Discovered Claude session descriptors excluding subagent transcripts.


        Raises
        ------
        None.

        """

        projects_dir = self._root() / "projects"
        if not projects_dir.is_dir():
            return []
        found: list[SessionDescriptor] = []
        for proj_dir in sorted(projects_dir.iterdir()):
            if not proj_dir.is_dir():
                continue
            for jsonl in sorted(proj_dir.glob("*.jsonl")):
                if "debug" in jsonl.name or not _is_uuid_stem(jsonl.stem):
                    continue
                desc = _quick_descriptor(jsonl)
                if desc is None:
                    continue
                if cwd_filter is not None and desc.cwd != cwd_filter:
                    continue
                found.append(desc)
        found.sort(key=lambda d: d.updated_at or "", reverse=True)
        return found

    def owns_path(self, path: str) -> bool:

        """

        Determine whether `path` is a Claude Code project JSONL file.


        Parameters
        ----------
        path : str
            Filesystem path inspected for Claude JSONL ownership.


        Returns
        -------
        owned : bool
            True when `path` is a readable non-subagent Claude transcript file.


        Raises
        ------
        None.

        """

        candidate = Path(path)
        if candidate.suffix != ".jsonl" or not candidate.is_file():
            return False
        if "subagents" in candidate.parts:
            return False
        if candidate.parent.parent == self._root() / "projects":
            return True
        try:
            first_lines = candidate.read_text(encoding="utf-8", errors="replace").splitlines()[:5]
        except OSError:
            return False
        return any('"parentUuid"' in line or '"sessionId"' in line for line in first_lines)

    def read_session(self, path_or_id: str) -> CanonicalSession:

        """

        Read one Claude Code session from path or discoverable identifier.


        Parameters
        ----------
        path_or_id : str
            Filesystem path or session identifier under the configured Claude projects directory.


        Returns
        -------
        CanonicalSession
            Canonical chronological timeline.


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
        return read_claude_session(
            path,
            claude_home=self._root(),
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

        Write a canonical timeline into Claude Code native storage using `journal`.


        Parameters
        ----------
        session : CanonicalSession
            Fitted canonical timeline ready for Claude emission.
        origin : OriginStamp
            Provenance stamp attached to the first prompt.
        options : TransferOptions
            Target options including `cwd_override` and `sync_memories`.
        journal : ITransactionJournal
            Transaction journal registering created targets and backups.


        Returns
        -------
        WrittenTarget
            Created target metadata and `claude --resume` command.


        Raises
        ------
        None.

        """

        return write_claude_session(
            session,
            origin=origin,
            options=options,
            claude_home=self._root(),
            journal=journal,
        )

    def resume_command(self, target_session_id: str, cwd: str | None) -> str:

        """

        Return the native CLI command resuming `target_session_id` in Claude Code.


        Parameters
        ----------
        target_session_id : str
            Created target session identifier.
        cwd : str | None
            Workspace directory context (unused when Claude resolves via slug).


        Returns
        -------
        command : str
            Shell command restoring the session in Claude Code.


        Raises
        ------
        None.

        """

        del cwd
        return f"claude --resume {target_session_id}"
