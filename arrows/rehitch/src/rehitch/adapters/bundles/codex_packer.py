import json
import re
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path

from rehitch.adapters.filesystem import is_safe_file_name, parse_jsonl_records, read_bounded_bytes
from rehitch.adapters.harnesses.codex.memory_io import sync_codex_memory_file
from rehitch.adapters.harnesses.codex.subagent_reader import _peek_matches_parent
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import INativeSessionPacker, ITransactionJournal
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

_ROLLOUT_STAMP_RE = re.compile(r"^(rollout-\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2})-")

_SIGNATURE_RE = re.compile(rb'"encrypted_content"\s*:\s*"[^"]')


# Codex resumes under the approval and sandbox settings of a rollout, and under its own configuration without them.
_PERMISSION_KEYS = frozenset(
    {
        "approval_policy",
        "approvals_reviewer",
        "requested_approvals_reviewer",
        "sandbox_policy",
        "file_system_sandbox_policy",
        "permission_profile",
        "active_permission_profile",
        "runtime_workspace_roots",
    }
)


def _drop_codex_permissions(payload: Mapping[str, object]) -> dict[str, object]:
    kept = {key: value for key, value in payload.items() if key not in _PERMISSION_KEYS}
    settings = kept.get("thread_settings")
    if isinstance(settings, Mapping):
        kept["thread_settings"] = _drop_codex_permissions(settings)
    return kept


def _rollout_target_path(codex_home: Path, orig_name: str, session_id: str) -> Path:
    match = _ROLLOUT_STAMP_RE.match(orig_name)
    if match is not None:
        prefix = match.group(1)
        date_part = prefix.removeprefix("rollout-")[:10]
        year, month, day = date_part.split("-")
        filename = f"{prefix}-{session_id}.jsonl"
    else:
        now = datetime.now(UTC)
        year, month, day = f"{now.year:04d}", f"{now.month:02d}", f"{now.day:02d}"
        filename = f"rollout-{now.strftime('%Y-%m-%dT%H-%M-%S')}-{session_id}.jsonl"
    return codex_home / "sessions" / year / month / day / filename


def _drop_codex_parent(meta: dict[str, object]) -> None:
    for key in ("parent_session_id", "parent_thread_id"):
        meta.pop(key, None)
    # The marks of a subagent go too, because a plain listing leaves out a rollout that has one.
    if meta.get("thread_source") == "subagent":
        del meta["thread_source"]
    source = meta.get("source")
    if isinstance(source, Mapping) and "subagent" in source:
        meta["source"] = "cli"


def _rewrite_codex_session_meta(
    payload: Mapping[str, object],
    *,
    session_id: str,
    effective_cwd: str,
    parent_session_id: str | None,
) -> dict[str, object]:
    updated = dict(payload)
    updated["cwd"] = effective_cwd
    if "session_id" in updated:
        updated["session_id"] = session_id
    if "id" in updated or "session_id" not in updated:
        updated["id"] = session_id
    if parent_session_id is None:
        _drop_codex_parent(updated)
    else:
        if "parent_session_id" in updated:
            updated["parent_session_id"] = parent_session_id
        if "parent_thread_id" in updated:
            updated["parent_thread_id"] = parent_session_id
        raw_source = updated.get("source")
        if isinstance(raw_source, Mapping) and isinstance(raw_source.get("subagent"), Mapping):
            sub_map = dict(raw_source["subagent"])
            if isinstance(sub_map.get("thread_spawn"), Mapping):
                spawn = dict(sub_map["thread_spawn"])
                if "parent_thread_id" in spawn:
                    spawn["parent_thread_id"] = parent_session_id
                if "parent_session_id" in spawn:
                    spawn["parent_session_id"] = parent_session_id
                sub_map["thread_spawn"] = spawn
            src_map = dict(raw_source)
            src_map["subagent"] = sub_map
            updated["source"] = src_map
    return updated


def _rewrite_codex_jsonl(
    raw_bytes: bytes,
    *,
    session_id: str,
    effective_cwd: str,
    parent_session_id: str | None = None,
) -> bytes:
    out_lines: list[str] = []
    for updated in parse_jsonl_records(raw_bytes, "bundled Codex rollout"):
        rtype = updated.get("type")
        payload = updated.get("payload")
        if rtype == "session_meta" and isinstance(payload, Mapping):
            updated["payload"] = _rewrite_codex_session_meta(
                payload,
                session_id=session_id,
                effective_cwd=effective_cwd,
                parent_session_id=parent_session_id,
            )
        elif rtype == "turn_context" and isinstance(payload, Mapping):
            updated["payload"] = {**_drop_codex_permissions(payload), "cwd": effective_cwd}
        elif rtype == "event_msg" and isinstance(payload, Mapping):
            updated["payload"] = _drop_codex_permissions(payload)
        out_lines.append(json.dumps(updated, ensure_ascii=False, separators=(",", ":")))
    return ("\n".join(out_lines) + ("\n" if out_lines else "")).encode("utf-8", "backslashreplace")


class CodexNativePacker(INativeSessionPacker):

    """

    Native OpenAI Codex rollout packer preserving raw rollouts, encrypted reasoning, and subagents.


    Usage
    -----
    Configure with a Codex home directory and `RehitchConfig` bounds, then pass to
    `BundleService` for bare cross-machine `codex -> bundle -> codex` transfers.
    ```python
    from pathlib import Path
    from rehitch.adapters.bundles import CodexNativePacker

    packer = CodexNativePacker(codex_home=Path("~/.codex").expanduser())
    ```

    """

    def __init__(self, codex_home: Path, config: RehitchConfig | None = None) -> None:

        """

        Bind the Codex configuration directory and byte bounds.


        Parameters
        ----------
        codex_home : Path
            Root Codex directory (`~/.codex`).
        config : RehitchConfig | None
            Runtime file size bounds.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._codex_home = codex_home
        self._config = config or RehitchConfig()

    def harness_id(self) -> HarnessId:

        """

        Return `"codex"` as this packer's harness identifier.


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

    def pack_native(
        self,
        source_path: str,
        session: CanonicalSession,
        *,
        include_memories: bool,
    ) -> NativeSessionPackage | None:

        """

        Capture the raw Codex rollout JSONL and linked sibling subagent rollouts.


        Parameters
        ----------
        source_path : str
            Path to the primary Codex rollout JSONL file.
        session : CanonicalSession
            Loaded canonical session supplying `session_id` and workspace path.
        include_memories : bool
            Memory preference (Codex workspace memories travel via canonical events to keep global store isolated).


        Returns
        -------
        package : NativeSessionPackage | None
            Captured native Codex rollout package, or `None` when a subagent rollout has a name no bundle
            can carry, since an import missing that run would fail read-back.


        Raises
        ------
        None.

        """

        del include_memories
        primary_path = Path(source_path)
        raw_primary, _ = read_bounded_bytes(
            primary_path,
            max_source_bytes=self._config.max_source_bytes,
            reject_symlink=True,
        )
        files: list[NativePayloadFile] = [
            NativePayloadFile(
                arcname="native/codex/primary.jsonl",
                role="native_primary",
                sidecar_kind="primary",
                relpath=primary_path.name if is_safe_file_name(primary_path.name) else None,
                data=raw_primary,
            )
        ]
        parent_dir = primary_path.parent
        if parent_dir.is_dir():
            for candidate in sorted(parent_dir.glob("rollout-*.jsonl")):
                if candidate == primary_path or candidate.is_symlink():
                    continue
                if not _peek_matches_parent(candidate, session.session_id):
                    continue
                if not is_safe_file_name(candidate.name):
                    return None
                try:
                    sub_bytes, _ = read_bounded_bytes(
                        candidate,
                        max_source_bytes=self._config.max_source_bytes,
                        reject_symlink=True,
                    )
                except CorruptSessionError:
                    continue
                files.append(
                    NativePayloadFile(
                        arcname=f"native/codex/subagents/{candidate.name}",
                        role="native_sidecar",
                        sidecar_kind="subagent",
                        relpath=candidate.name,
                        data=sub_bytes,
                    )
                )
        return NativeSessionPackage(
            harness="codex",
            session_id=session.session_id,
            source_cwd=session.cwd,
            files=tuple(files),
            children_hold_signatures=any(
                item.sidecar_kind == "subagent" and _SIGNATURE_RE.search(item.data) for item in files
            ),
        )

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

        Install raw Codex rollout and subagent files with remapped `cwd` and session IDs.


        Parameters
        ----------
        package : NativeSessionPackage
            Native Codex rollout payload from a verified `.rehitch` bundle.
        canonical_session : CanonicalSession
            Canonical session supplying project-scoped memories when `--sync-memories` is enabled.
        effective_cwd : str
            Local Machine 2 workspace path written into `session_meta` and `turn_context`.
        options : ImportOptions
            Import flags controlling ID preservation and memory synchronization.
        journal : ITransactionJournal
            Transactional filesystem journal committing or rolling back all writes.


        Returns
        -------
        WrittenTarget
            Installed rollout path, subagent/memory sidecars, target UUID, and `codex resume` command.


        Raises
        ------
        CorruptSessionError
            When the primary rollout is missing or malformed, or the session ID cannot be preserved.

        """

        primary_item = next((f for f in package.files if f.role == "native_primary"), None)
        if primary_item is None:
            raise CorruptSessionError("Native Codex bundle is missing its primary rollout JSONL.")

        target_session_id = choose_target_session_id(
            "codex", package.session_id, preserve=options.preserve_session_id
        )
        orig_name = primary_item.relpath or f"rollout-{target_session_id}.jsonl"
        target_path = _rollout_target_path(self._codex_home, orig_name, target_session_id)
        rewritten = _rewrite_codex_jsonl(
            primary_item.data,
            session_id=target_session_id,
            effective_cwd=effective_cwd,
        )
        journal.write_bytes_exclusive(str(target_path), rewritten)

        sidecars: list[str] = []
        for item in package.files:
            if item.sidecar_kind != "subagent":
                continue
            sub_id = str(uuid.uuid4())
            sub_orig = item.relpath or f"rollout-{sub_id}.jsonl"
            sub_target = target_path.parent / _rollout_target_path(self._codex_home, sub_orig, sub_id).name
            sub_bytes = _rewrite_codex_jsonl(
                item.data,
                session_id=sub_id,
                effective_cwd=effective_cwd,
                parent_session_id=target_session_id,
            )
            journal.write_bytes_exclusive(str(sub_target), sub_bytes)
            sidecars.append(str(sub_target))

        if options.sync_memories:
            memories = [ev for ev in canonical_session.events if isinstance(ev, MemorySnapshotEvent)]
            if memories:
                synced = sync_codex_memory_file(
                    self._codex_home, effective_cwd, "codex", memories, journal
                )
                if synced is not None:
                    sidecars.append(synced)

        return WrittenTarget(
            target_harness="codex",
            target_session_id=target_session_id,
            primary_path=str(target_path),
            sidecar_paths=tuple(sidecars),
            resume_command=f"codex resume {target_session_id}",
        )
