import json
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import (
    MAX_SOURCE_BYTES,
    find_program,
    paths_match,
    program_env,
    resolve_paths,
)
from rehitch.adapters.harnesses.claude.domain_to_native import write_claude_session
from rehitch.adapters.harnesses.claude.native_to_domain import (
    is_claude_local_command_wrapper,
    read_claude_session,
)
from rehitch.core.config import RehitchConfig
from rehitch.core.json_text import load_json
from rehitch.domain.exceptions import SessionNotFoundError
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget

_CLAUDE_RECORD_TYPES = frozenset(
    {
        "user",
        "assistant",
        "system",
        "progress",
        "file-history-snapshot",
        "last-prompt",
        "custom-title",
        "ai-title",
        "summary",
    }
)


def _is_uuid_stem(stem: str) -> bool:
    try:
        parsed = uuid.UUID(stem)
    except ValueError:
        return False
    return parsed.version == 4 and str(parsed) == stem.lower()


def _snippet_from_text(text: object) -> str | None:
    if isinstance(text, str) and text.strip() and not is_claude_local_command_wrapper(text):
        return text.strip().splitlines()[0][:80]
    return None


def _extract_prompt_snippet(rec: dict[str, object]) -> str | None:
    if rec.get("type") != "user" or bool(rec.get("isMeta")):
        return None
    msg = rec.get("message")
    if not isinstance(msg, dict):
        return None
    content = msg.get("content")
    direct = _snippet_from_text(content)
    if direct is not None:
        return direct
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                snippet = _snippet_from_text(item.get("text"))
                if snippet is not None:
                    return snippet
    return None


def _accumulate_descriptor_title(
    rec: dict[str, object],
    meta: dict[str, str | None],
    flags: dict[str, bool],
) -> None:
    rtype = rec.get("type")
    if rtype == "custom-title":
        t_val = rec.get("customTitle")
        if isinstance(t_val, str) and t_val.strip():
            meta["title"] = t_val.strip()
            flags["custom_title"] = True
    elif rtype == "ai-title" and not flags["custom_title"]:
        t_val = rec.get("aiTitle")
        if isinstance(t_val, str) and t_val.strip():
            meta["title"] = t_val.strip()
    elif rtype == "summary" and meta["title"] is None:
        s_val = rec.get("summary")
        if isinstance(s_val, str) and s_val.strip():
            meta["fallback_title"] = s_val.strip()[:80]
    elif meta["fallback_title"] is None:
        if snippet := _extract_prompt_snippet(rec):
            meta["fallback_title"] = snippet


def _accumulate_descriptor_fields(
    rec: dict[str, object],
    meta: dict[str, str | None],
    flags: dict[str, bool],
) -> None:
    sid = rec.get("sessionId")
    if isinstance(sid, str) and sid.strip():
        meta["session_id"] = sid.strip()
    cwd_val = rec.get("cwd")
    if isinstance(cwd_val, str) and cwd_val.strip():
        meta["cwd"] = cwd_val.strip()
    _accumulate_descriptor_title(rec, meta, flags)
    msg = rec.get("message")
    if meta["model"] is None and isinstance(msg, dict) and isinstance(msg.get("model"), str):
        candidate = str(msg["model"]).strip()
        if candidate and not candidate.startswith("<"):
            meta["model"] = candidate
    ts = rec.get("timestamp")
    if isinstance(ts, str) and ts.strip():
        meta["started_at"] = meta["started_at"] or ts.strip()
        meta["updated_at"] = ts.strip()


def _quick_descriptor(path: Path, max_source_bytes: int = MAX_SOURCE_BYTES) -> SessionDescriptor | None:
    try:
        if path.is_symlink():
            return None
        stat = path.stat()
    except OSError:
        return None
    if stat.st_size > max_source_bytes:
        return None
    meta: dict[str, str | None] = {
        "session_id": path.stem,
        "cwd": None,
        "title": None,
        "fallback_title": None,
        "model": None,
        "started_at": None,
        "updated_at": None,
    }
    flags = {"custom_title": False}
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
                if isinstance(rec, dict):
                    _accumulate_descriptor_fields(rec, meta, flags)
    except OSError:
        return None

    updated_at = meta["updated_at"] or datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat().replace("+00:00", "Z")
    return SessionDescriptor(
        session_id=meta["session_id"] or path.stem,
        harness="claude",
        source_path=str(path),
        cwd=meta["cwd"],
        title=meta["title"] or meta["fallback_title"],
        primary_model=meta["model"],
        started_at=meta["started_at"],
        updated_at=updated_at,
        byte_size=stat.st_size,
        is_subagent=False,
    )


def _looks_like_claude_record(obj: dict[str, object]) -> bool:
    if "payload" in obj or obj.get("type") in {"session_meta", "turn_context", "event_msg", "response_item"}:
        return False
    if "parentUuid" in obj:
        return True
    return "sessionId" in obj and obj.get("type") in _CLAUDE_RECORD_TYPES


def _head_matches_claude(candidate: Path) -> bool:
    try:
        with candidate.open("rb") as handle:
            head = handle.read(65_536).decode("utf-8", errors="replace")
    except OSError:
        return False
    checked = 0
    for raw_line in head.split("\n"):
        line = raw_line.rstrip("\r").strip().lstrip("\ufeff")
        if not line:
            continue
        checked += 1
        try:
            obj = load_json(line)
        except json.JSONDecodeError:
            if checked >= 5:
                break
            continue
        if isinstance(obj, dict) and _looks_like_claude_record(obj):
            return True
        if checked >= 5:
            break
    return False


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

        binary = find_program("claude")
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
                desc = _quick_descriptor(jsonl, self._config.max_source_bytes)
                if desc is None:
                    continue
                if cwd_filter is not None and not paths_match(desc.cwd, cwd_filter):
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
        if "subagents" in candidate.parts or "debug" in candidate.name:
            return False
        try:
            projects_resolved = (self._root() / "projects").resolve()
            if candidate.resolve().parent.parent == projects_resolved:
                return _is_uuid_stem(candidate.stem)
        except OSError:
            pass
        return _head_matches_claude(candidate)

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
        SessionNotFoundError
            When `path_or_id` matches neither an existing file nor a discovered Claude session ID.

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
                raise SessionNotFoundError(f"Claude session not found: {path_or_id}")
            path = Path(matched.source_path)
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
