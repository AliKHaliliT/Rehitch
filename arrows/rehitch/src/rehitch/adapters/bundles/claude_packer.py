import glob
import json
import re
from collections.abc import Sequence
from pathlib import Path

from rehitch.adapters.filesystem import (
    claude_project_slug,
    is_safe_file_name,
    parse_jsonl_records,
    read_bounded_bytes,
    storable_relpath,
)
from rehitch.adapters.harnesses.claude.memory_io import sync_claude_memory_file
from rehitch.adapters.harnesses.claude.todo_plan_io import find_plan_slug
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import INativeSessionPacker, ITransactionJournal
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.bundles import (
    ImportOptions,
    NativePayloadFile,
    NativeSessionPackage,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.transfers import WrittenTarget
from rehitch.services.bundles import choose_target_session_id

_SIGNATURE_RE = re.compile(rb'"signature"\s*:\s*"[^"]')


def _plan_stem(target_session_id: str) -> str:
    # Every session finds its plan by a name, so an imported one gets a name that no stored session has.
    return f"rehitch-{target_session_id}"


def _rewrite_claude_jsonl(raw_bytes: bytes, target_session_id: str, effective_cwd: str) -> bytes:
    out_lines: list[str] = []
    for updated in parse_jsonl_records(raw_bytes, "bundled Claude transcript"):
        # Claude Code resumes in the mode a transcript names, and only the user of this machine may choose it.
        if updated.pop("permissionMode", None) is not None and updated.get("type") == "permission-mode":
            continue
        if "cwd" in updated or updated.get("type") in {"user", "assistant", "system"}:
            updated["cwd"] = effective_cwd
        # A session that continues another keeps records under the older ID, so no single recorded ID covers them all.
        if "sessionId" in updated:
            updated["sessionId"] = target_session_id
        if "slug" in updated:
            updated["slug"] = _plan_stem(target_session_id)
        out_lines.append(json.dumps(updated, ensure_ascii=False, separators=(",", ":")))
    return ("\n".join(out_lines) + ("\n" if out_lines else "")).encode("utf-8", "backslashreplace")


def _collect_claude_subagents(
    primary_path: Path,
    session_id: str,
    max_source_bytes: int,
) -> list[NativePayloadFile] | None:
    out: list[NativePayloadFile] = []
    if not is_safe_file_name(session_id):
        return out
    sub_dir = primary_path.parent / session_id / "subagents"
    if not sub_dir.is_dir() or sub_dir.is_symlink():
        return out
    for candidate in sorted(sub_dir.glob("agent-*.jsonl")):
        if candidate.is_symlink():
            continue
        if not is_safe_file_name(candidate.name):
            return None
        try:
            data, _ = read_bounded_bytes(candidate, max_source_bytes=max_source_bytes, reject_symlink=True)
        except CorruptSessionError:
            continue
        out.append(
            NativePayloadFile(
                arcname=f"native/claude/subagents/{candidate.name}",
                role="native_sidecar",
                sidecar_kind="subagent",
                relpath=candidate.name,
                data=data,
            )
        )
    return out


def _collect_claude_todos(
    claude_home: Path,
    session_id: str,
) -> list[NativePayloadFile]:
    out: list[NativePayloadFile] = []
    todos_dir = claude_home / "todos"
    if not todos_dir.is_dir() or todos_dir.is_symlink() or not is_safe_file_name(session_id):
        return out
    for candidate in sorted(todos_dir.glob(f"{glob.escape(session_id)}*.json")):
        if candidate.is_symlink() or not is_safe_file_name(candidate.name):
            continue
        try:
            data, _ = read_bounded_bytes(candidate, max_source_bytes=4_194_304, reject_symlink=True)
        except CorruptSessionError:
            continue
        out.append(
            NativePayloadFile(
                arcname=f"native/claude/todos/{candidate.name}",
                role="artifact",
                sidecar_kind="todo",
                relpath=candidate.name,
                data=data,
            )
        )
    return out


def _collect_claude_plans(
    claude_home: Path,
    session: CanonicalSession,
) -> list[NativePayloadFile]:
    out: list[NativePayloadFile] = []
    plans_dir = claude_home / "plans"
    if not plans_dir.is_dir() or plans_dir.is_symlink():
        return out
    seen: set[str] = set()
    for ev in session.events:
        if not isinstance(ev, ArtifactSnapshotEvent) or not ev.source_relpath.startswith("plans/"):
            continue
        name = Path(ev.source_relpath).name
        if not is_safe_file_name(name) or name in seen:
            continue
        candidate = plans_dir / name
        if not candidate.is_file() or candidate.is_symlink():
            continue
        try:
            data, _ = read_bounded_bytes(candidate, max_source_bytes=4_194_304, reject_symlink=True)
        except CorruptSessionError:
            continue
        seen.add(name)
        out.append(
            NativePayloadFile(
                arcname=f"native/claude/plans/{name}",
                role="artifact",
                sidecar_kind="plan",
                relpath=name,
                data=data,
            )
        )
    return out


def _restore_claude_plans(
    claude_home: Path,
    plans: Sequence[NativePayloadFile],
    slug: str | None,
    target_session_id: str,
    journal: ITransactionJournal,
) -> list[str]:
    written: list[str] = []
    stem = _plan_stem(target_session_id)
    for number, item in enumerate(plans, start=1):
        # Only the plan that the transcript calls its own may be found under the name of the session.
        name = stem if _sidecar_name(item) == f"{slug}.md" else f"{stem}-{number}"
        path = claude_home / "plans" / f"{name}.md"
        journal.write_bytes_exclusive(str(path), item.data)
        written.append(str(path))
    return written


def _sidecar_name(item: NativePayloadFile) -> str:
    name = item.relpath or Path(item.arcname).name
    if not is_safe_file_name(name):
        raise CorruptSessionError(f"Unsafe Claude sidecar name in bundle: {name!r}")
    return name


def _collect_claude_memories(
    claude_home: Path,
    primary_path: Path,
    cwd: str | None,
) -> list[NativePayloadFile]:
    mem_dir = primary_path.parent / "memory"
    if not mem_dir.is_dir() and cwd:
        mem_dir = claude_home / "projects" / claude_project_slug(cwd) / "memory"
    if not mem_dir.is_dir() or mem_dir.is_symlink():
        return []
    out: list[NativePayloadFile] = []
    for candidate in sorted(mem_dir.glob("*.md")):
        if candidate.is_symlink() or not is_safe_file_name(candidate.name):
            continue
        try:
            data, _ = read_bounded_bytes(candidate, max_source_bytes=1_048_576, reject_symlink=True)
        except CorruptSessionError:
            continue
        out.append(
            NativePayloadFile(
                arcname=f"native/claude/memory/{candidate.name}",
                role="memory",
                sidecar_kind="memory",
                relpath=candidate.name,
                data=data,
            )
        )
    return out


def _restore_claude_memories(
    claude_home: Path,
    effective_cwd: str,
    memory_files: list[NativePayloadFile],
    canonical_session: CanonicalSession,
    journal: ITransactionJournal,
) -> list[str]:
    sidecars: list[str] = []
    mem_dir = claude_home / "projects" / claude_project_slug(effective_cwd) / "memory"
    need_merge = False
    taken: set[str] = set()
    for item in memory_files:
        name = item.relpath or Path(item.arcname).name
        if not name.endswith(".md"):
            continue
        target = mem_dir / storable_relpath(name, taken)
        normalized = item.data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        if name == "MEMORY.md":
            if target.exists():
                need_merge = True
            else:
                journal.write_bytes_exclusive(str(target), normalized.encode("utf-8"))
                sidecars.append(str(target))
        elif not target.exists():
            journal.write_bytes_exclusive(str(target), normalized.encode("utf-8"))
            sidecars.append(str(target))
        else:
            need_merge = True
    if need_merge:
        memories = [ev for ev in canonical_session.events if isinstance(ev, MemorySnapshotEvent)]
        if memories:
            merged = sync_claude_memory_file(claude_home, effective_cwd, "claude", memories, journal)
            if merged is not None:
                sidecars.append(merged)
    return sidecars


class ClaudeNativePacker(INativeSessionPacker):

    """

    Native Claude Code file packer preserving raw transcripts, subagents, todos, plans, and memories.


    Usage
    -----
    Configure with a Claude home directory and `RehitchConfig` bounds, then pass to
    `BundleService` for bare cross-machine `claude -> bundle -> claude` transfers.
    ```python
    from pathlib import Path
    from rehitch.adapters.bundles import ClaudeNativePacker

    packer = ClaudeNativePacker(claude_home=Path("~/.claude").expanduser())
    ```

    """

    def __init__(self, claude_home: Path, config: RehitchConfig | None = None) -> None:

        """

        Bind the Claude Code store root and byte limits.


        Parameters
        ----------
        claude_home : Path
            Root Claude configuration directory (`~/.claude`).
        config : RehitchConfig | None
            Runtime file size bounds.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._claude_home = claude_home
        self._config = config or RehitchConfig()

    def harness_id(self) -> HarnessId:

        """

        Return `"claude"` as this packer's harness identifier.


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

    def pack_native(
        self,
        source_path: str,
        session: CanonicalSession,
        *,
        include_memories: bool,
    ) -> NativeSessionPackage | None:

        """

        Capture raw Claude JSONL, subagents, todos, referenced plans, and optional project memories.


        Parameters
        ----------
        source_path : str
            Path to the source Claude `.jsonl` transcript file.
        session : CanonicalSession
            Loaded canonical session supplying session ID, workspace path, and plan references.
        include_memories : bool
            When true, include `<project>/memory/*.md` files in the native package.


        Returns
        -------
        package : NativeSessionPackage | None
            Captured native Claude files ready for hybrid `.rehitch` bundling, or `None` when a subagent
            file has a name no bundle can carry, since an import missing that run would fail read-back.


        Raises
        ------
        None.

        """

        primary_path = Path(source_path)
        raw_primary, _ = read_bounded_bytes(
            primary_path,
            max_source_bytes=self._config.max_source_bytes,
            reject_symlink=True,
        )
        files: list[NativePayloadFile] = [
            NativePayloadFile(
                arcname="native/claude/primary.jsonl",
                role="native_primary",
                sidecar_kind="primary",
                relpath=primary_path.name if is_safe_file_name(primary_path.name) else None,
                data=raw_primary,
            )
        ]
        subagents = _collect_claude_subagents(primary_path, session.session_id, self._config.max_source_bytes)
        if subagents is None:
            return None
        files.extend(subagents)
        files.extend(_collect_claude_todos(self._claude_home, session.session_id))
        files.extend(_collect_claude_plans(self._claude_home, session))
        if include_memories:
            files.extend(_collect_claude_memories(self._claude_home, primary_path, session.cwd))
        return NativeSessionPackage(
            harness="claude",
            session_id=session.session_id,
            source_cwd=session.cwd,
            files=tuple(files),
            children_hold_signatures=any(
                item.sidecar_kind == "subagent" and _SIGNATURE_RE.search(item.data) for item in files
            ),
        )

    def _restore_sidecar(
        self,
        item: NativePayloadFile,
        project_dir: Path,
        old_session_id: str,
        target_session_id: str,
        effective_cwd: str,
        journal: ITransactionJournal,
        sidecars: list[str],
        memory_files: list[NativePayloadFile],
    ) -> None:
        name = _sidecar_name(item)
        if item.sidecar_kind == "subagent":
            sub_path = project_dir / target_session_id / "subagents" / name
            rewritten_sub = _rewrite_claude_jsonl(item.data, target_session_id, effective_cwd)
            journal.write_bytes_exclusive(str(sub_path), rewritten_sub)
            sidecars.append(str(sub_path))
        elif item.sidecar_kind == "todo":
            if not old_session_id or not name.startswith(old_session_id):
                raise CorruptSessionError(f"Claude task list in bundle belongs to another session: {name!r}")
            todo_path = self._claude_home / "todos" / name.replace(old_session_id, target_session_id)
            journal.write_bytes_exclusive(str(todo_path), item.data)
            sidecars.append(str(todo_path))
        elif item.sidecar_kind == "memory":
            memory_files.append(item)

    def check_native(self, package: NativeSessionPackage) -> None:

        """

        Find nothing to refuse ahead of an import, since every check of this harness reads the records it writes.


        Parameters
        ----------
        package : NativeSessionPackage
            Native payload extracted from a verified `.rehitch` archive.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

    def unpack_native(
        self,
        package: NativeSessionPackage,
        canonical_session: CanonicalSession,
        effective_cwd: str,
        options: ImportOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:

        """

        Install raw Claude files into the target machine's project slug directory with remapped `cwd`.


        Parameters
        ----------
        package : NativeSessionPackage
            Native Claude payload extracted from a verified `.rehitch` archive.
        canonical_session : CanonicalSession
            Canonical session supplying fallback memory snapshots when merging into an existing `MEMORY.md`.
        effective_cwd : str
            Local Machine 2 workspace path rewritten onto every transcript record and project slug.
        options : ImportOptions
            Import flags controlling ID preservation and memory synchronization.
        journal : ITransactionJournal
            Transactional filesystem journal committing or rolling back all created files.


        Returns
        -------
        WrittenTarget
            Primary installed JSONL path, sidecars, target session UUID, and `claude --resume` command.


        Raises
        ------
        CorruptSessionError
            When the native package is missing its primary transcript or contains malformed JSONL,
            names an unsafe sidecar or a task list of another session, or carries a session ID that
            cannot be preserved.

        """

        primary_item = next((f for f in package.files if f.role == "native_primary"), None)
        if primary_item is None:
            raise CorruptSessionError("Native Claude bundle is missing its primary JSONL transcript.")

        target_session_id = choose_target_session_id(
            "claude", package.session_id, preserve=options.preserve_session_id
        )
        project_dir = self._claude_home / "projects" / claude_project_slug(effective_cwd)
        target_path = project_dir / f"{target_session_id}.jsonl"
        rewritten_primary = _rewrite_claude_jsonl(primary_item.data, target_session_id, effective_cwd)
        journal.write_bytes_exclusive(str(target_path), rewritten_primary)

        sidecars: list[str] = []
        memory_files: list[NativePayloadFile] = []
        for item in package.files:
            if item.role != "native_primary":
                self._restore_sidecar(
                    item,
                    project_dir,
                    package.session_id,
                    target_session_id,
                    effective_cwd,
                    journal,
                    sidecars,
                    memory_files,
                )

        sidecars.extend(
            _restore_claude_plans(
                self._claude_home,
                [item for item in package.files if item.sidecar_kind == "plan"],
                find_plan_slug(parse_jsonl_records(primary_item.data, "bundled Claude transcript")),
                target_session_id,
                journal,
            )
        )
        if options.sync_memories and memory_files:
            sidecars.extend(
                _restore_claude_memories(
                    self._claude_home,
                    effective_cwd,
                    memory_files,
                    canonical_session,
                    journal,
                )
            )

        return WrittenTarget(
            target_harness="claude",
            target_session_id=target_session_id,
            primary_path=str(target_path),
            sidecar_paths=tuple(sidecars),
            resume_command=f"claude --resume {target_session_id}",
        )
