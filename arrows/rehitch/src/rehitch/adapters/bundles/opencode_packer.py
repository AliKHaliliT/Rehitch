import json
import re
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path

from rehitch.adapters.filesystem import is_safe_file_name, read_bounded_bytes, resolve_paths
from rehitch.adapters.harnesses.opencode.adapter import (
    _import_commands,
    _locate_import,
    _refuse_untested_version,
)
from rehitch.adapters.harnesses.opencode.cli_bridge import (
    IOpenCodeCliBridge,
    SubprocessOpenCodeBridge,
)
from rehitch.adapters.harnesses.opencode.db_reader import read_opencode_db_bundle
from rehitch.adapters.harnesses.opencode.native_to_domain import (
    child_bundle_path,
    load_bundle_files,
    parse_opencode_bundle,
)
from rehitch.core.config import RehitchConfig
from rehitch.core.json_text import load_json
from rehitch.domain.exceptions import (
    CorruptSessionError,
    SessionNotFoundError,
    TargetConflictError,
)
from rehitch.domain.interfaces import INativeSessionPacker, ITransactionJournal
from rehitch.domain.schemas.bundles import (
    ImportOptions,
    NativePayloadFile,
    NativeSessionPackage,
)
from rehitch.domain.schemas.events import ReasoningSummaryEvent
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.transfers import WrittenTarget
from rehitch.services.bundles import choose_target_session_id


_CHILD_KIND = "opencode_child_bundle"
_ID_RE = re.compile(r"(?:ses|msg)_[0-9A-Za-z_-]+")
# A fork, a revert, and a workspace point at records of the source machine. The rules of a session come after the
# user's own, and OpenCode lets the last matching rule win.
_LEFT_BEHIND = frozenset({"parentID", "parent_id", "permission", "permissions", "fork", "revert", "directory"})
_NO_TOKENS = {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}}


def _load_bundle(raw_bytes: bytes) -> tuple[dict[str, object], list[dict[str, object]]]:
    try:
        loaded = load_json(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CorruptSessionError(f"Malformed OpenCode native bundle JSON: {exc}") from exc
    if not isinstance(loaded, Mapping) or not isinstance(loaded.get("info"), Mapping):
        raise CorruptSessionError("OpenCode native bundle missing required 'info' object.")
    raw_messages = loaded.get("messages")
    messages = [dict(entry) for entry in raw_messages if isinstance(entry, Mapping)] if isinstance(raw_messages, list) else []
    return dict(loaded["info"]), messages


def _replace_ids(value: object, new_ids: Mapping[str, str]) -> object:
    if isinstance(value, str):
        return _ID_RE.sub(lambda match: new_ids.get(match.group(0), match.group(0)), value)
    if isinstance(value, Mapping):
        return {key: _replace_ids(item, new_ids) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_ids(item, new_ids) for item in value]
    return value


def _settle_tool(part: dict[str, object]) -> dict[str, object]:
    state = part.get("state")
    if not isinstance(state, Mapping) or state.get("status") not in {"streaming", "running"}:
        return part
    given = state.get("input")
    settled = {
        "status": "error",
        "input": given if isinstance(given, Mapping) else {"raw_input": given},
        "error": {"type": "aborted", "message": "Tool execution was interrupted"},
    }
    return {**part, "state": settled}


def _rewrite_message(
    message: dict[str, object], session_ids: Mapping[str, str], message_ids: Mapping[str, str]
) -> dict[str, object]:
    # Only a field OpenCode writes itself refers to a message by its ID. A session can be named in any text.
    updated = {
        key: _replace_ids(value, message_ids) if key in {"id", "metadata", "info"} else value
        for key, value in message.items()
    }
    content = message.get("content")
    if isinstance(content, list):
        updated["content"] = [_settle_tool(dict(part)) for part in content if isinstance(part, Mapping)]
    updated = {key: _replace_ids(value, session_ids) for key, value in updated.items()}
    time = message.get("time")
    if message.get("type") == "assistant" and isinstance(time, Mapping) and not time.get("completed"):
        # OpenCode leaves an answer without an end out of an import.
        updated["time"] = {**time, "completed": time.get("streamed") or time.get("created")}
    return updated


def _rewrite_bundle(
    info: Mapping[str, object],
    messages: Sequence[dict[str, object]],
    target_session_id: str,
    parent_id: str | None,
    effective_cwd: str,
) -> bytes:
    updated = {
        "projectID": "global",
        "cost": 0,
        "tokens": _NO_TOKENS,
        **{key: value for key, value in info.items() if key not in _LEFT_BEHIND},
        "id": target_session_id,
        **({"parentID": parent_id} if parent_id is not None else {}),
        "location": {"directory": effective_cwd},
    }
    payload = {"info": updated, "messages": messages}
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8", "backslashreplace")


def _rewrite_family(
    raw_bundles: Sequence[bytes],
    target_session_id: str,
    effective_cwd: str,
) -> tuple[list[tuple[str, bytes]], dict[str, str]]:
    loaded = [_load_bundle(raw) for raw in raw_bundles]
    session_ids = {str(loaded[0][0].get("id")): target_session_id}
    message_ids: dict[str, str] = {}
    for info, _ in loaded[1:]:
        old_id = str(info.get("id"))
        if _ID_RE.fullmatch(old_id) is None or old_id in session_ids or info.get("parentID") not in session_ids:
            raise CorruptSessionError(
                f"OpenCode child session {old_id!r} in this bundle does not belong to a session that comes before it."
            )
        session_ids[old_id] = choose_target_session_id("opencode", old_id, preserve=False)
    for _, messages in loaded:
        for message in messages:
            # OpenCode refuses a message ID it holds already, and a second copy of a session brings every one again.
            fresh = f"msg_{uuid.uuid4().hex}"
            old_message_id = message.setdefault("id", fresh)
            if isinstance(old_message_id, str):
                message_ids.setdefault(old_message_id, fresh)
    renamed = session_ids if len(loaded) > 1 else {}
    family: list[tuple[str, bytes]] = []
    for info, messages in loaded:
        session_id = session_ids[str(info.get("id"))]
        parent_id = session_ids[str(info.get("parentID"))] if family else None
        rewritten = [_rewrite_message(message, renamed, message_ids) for message in messages]
        family.append((session_id, _rewrite_bundle(info, rewritten, session_id, parent_id, effective_cwd)))
    return family, renamed


def _dump_bundle(bundle: Mapping[str, object]) -> bytes:
    return (json.dumps(bundle, ensure_ascii=False, indent=2) + "\n").encode("utf-8", "backslashreplace")


def _child_items(package: NativeSessionPackage) -> list[NativePayloadFile]:
    items = [item for item in package.files if item.sidecar_kind == _CHILD_KIND]
    return sorted(items, key=lambda item: int(re.sub(r"\D", "", item.arcname) or 0))


def _holds_signatures(bundle: Mapping[str, object]) -> bool:
    session = parse_opencode_bundle(bundle, source_path="child", source_sha256="0" * 64)
    return any(isinstance(event, ReasoningSummaryEvent) and event.opaque_signature_omitted for event in session.events)


def _holds_memories(bundle: Mapping[str, object]) -> bool:
    session = parse_opencode_bundle(bundle, source_path="child", source_sha256="0" * 64)
    return any(isinstance(event, MemorySnapshotEvent) for event in session.events)


def _is_importable(bundle: Mapping[str, object]) -> bool:
    # OpenCode 1.x keeps the text of a message in separate parts, and `opencode session import` takes no such message.
    messages = bundle.get("messages")
    return isinstance(messages, list) and not any(isinstance(msg, Mapping) and "parts" in msg for msg in messages)


class OpenCodeNativePacker(INativeSessionPacker):

    """

    Native OpenCode v2 JSON bundle packer that brings child sessions along under new IDs.


    Usage
    -----
    Configure with OpenCode bundle output directory, `RehitchConfig`, and optional CLI bridge
    for bare cross-machine `opencode -> bundle -> opencode` transfers.
    ```python
    from pathlib import Path
    from rehitch.adapters.bundles import OpenCodeNativePacker

    packer = OpenCodeNativePacker(bundles_dir=Path("/tmp/bundles"))
    ```

    """

    def __init__(
        self,
        bundles_dir: Path,
        config: RehitchConfig | None = None,
        cli_bridge: IOpenCodeCliBridge | None = None,
        opencode_db_path: Path | None = None,
    ) -> None:

        """

        Bind OpenCode bundle output directory, bounds, CLI import/export bridge, and session database.


        Parameters
        ----------
        bundles_dir : Path
            Directory holding generated `.opencode.json` standalone bundles.
        config : RehitchConfig | None
            Runtime byte and record bounds.
        cli_bridge : IOpenCodeCliBridge | None
            Optional CLI wrapper used for `opencode session import/export --standalone`.
        opencode_db_path : Path | None
            Optional OpenCode database read to find a session a preserved id would collide with; defaults to host resolution.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._bundles_dir = bundles_dir
        self._config = config or RehitchConfig()
        self._cli_bridge = cli_bridge or SubprocessOpenCodeBridge()
        self._db_path = opencode_db_path

    def harness_id(self) -> HarnessId:

        """

        Return `"opencode"` as this packer's harness identifier.


        Parameters
        ----------
        None.


        Returns
        -------
        HarnessId
            Literal `"opencode"`.


        Raises
        ------
        None.

        """

        return "opencode"

    def pack_native(
        self,
        source_path: str,
        session: CanonicalSession,
        *,
        include_memories: bool,
    ) -> NativeSessionPackage | None:

        """

        Capture an OpenCode native v2 bundle directly from a standalone file or read-only `opencode.db`.


        Parameters
        ----------
        source_path : str
            Path to a `.opencode.json` file or `opencode.db#<session_id>` locator.
        session : CanonicalSession
            Loaded canonical session supplying identifier and workspace path.
        include_memories : bool
            Whether a child session may hold memories an earlier transfer put into it. OpenCode has no memory
            files of its own.


        Returns
        -------
        package : NativeSessionPackage | None
            Captured native OpenCode JSON of the session and its descendants, or `None` for a session of
            OpenCode 1.x, whose messages no later release imports, and for a child with memories that stay behind.


        Raises
        ------
        None.

        """

        candidate = Path(source_path)
        children: Sequence[tuple[str, Mapping[str, object]]]
        if candidate.is_file():
            raw_bytes, _ = read_bounded_bytes(
                candidate,
                max_source_bytes=self._config.max_source_bytes,
                reject_symlink=True,
            )
            stored, _, children = load_bundle_files(candidate, self._config.max_source_bytes)
            file_name = candidate.name
        elif "#" in source_path:
            db_part, sid = source_path.rsplit("#", 1)
            bundle, children = read_opencode_db_bundle(
                Path(db_part),
                sid,
                self._config.max_records,
                max_source_bytes=self._config.max_source_bytes,
            )
            stored, raw_bytes = bundle, _dump_bundle(bundle)
            file_name = f"{sid}.opencode.json"
        else:
            return None
        if not all(_is_importable(bundle) for bundle in (stored, *(child for _, child in children))):
            return None
        if not include_memories and any(_holds_memories(child) for _, child in children):
            return None

        return NativeSessionPackage(
            harness="opencode",
            session_id=session.session_id,
            source_cwd=session.cwd,
            files=(
                NativePayloadFile(
                    arcname="native/opencode/bundle.json",
                    role="native_primary",
                    sidecar_kind="opencode_bundle",
                    relpath=file_name if is_safe_file_name(file_name) else None,
                    data=raw_bytes,
                ),
                *(
                    NativePayloadFile(
                        arcname=f"native/opencode/children/{number}.json",
                        role="native_sidecar",
                        sidecar_kind=_CHILD_KIND,
                        relpath=f"{number}.json",
                        data=_dump_bundle(child),
                    )
                    for number, (_, child) in enumerate(children, start=1)
                ),
            ),
            children_hold_signatures=any(_holds_signatures(child) for _, child in children),
        )

    def _effective_db(self) -> Path:
        return self._db_path if self._db_path is not None else resolve_paths().opencode_db_path

    def _refuse_stored_session(self, session_id: str) -> None:
        # Rollback deletes the session by id, so an id the store already holds must never get that far.
        db_path = self._effective_db()
        if not db_path.is_file():
            return
        try:
            read_opencode_db_bundle(
                db_path,
                session_id,
                self._config.max_records,
                max_source_bytes=self._config.max_source_bytes,
            )
        except SessionNotFoundError:
            return
        raise TargetConflictError(
            f"OpenCode already holds session '{session_id}'; re-run without --preserve-id to import a copy."
        )

    def _register_cli_rollback(self, target_session_id: str, journal: ITransactionJournal) -> None:
        delete_fn = getattr(self._cli_bridge, "delete_session", None)
        if callable(delete_fn):
            def _cleanup() -> None:
                delete_fn(target_session_id)

            journal.register_cleanup(_cleanup)

    def check_native(self, package: NativeSessionPackage) -> None:

        """

        Refuse a package whose sessions an import would refuse, without writing anything.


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

        children = _child_items(package)
        primary = [item.data for item in package.files if item.role == "native_primary"]
        if primary:
            _rewrite_family([*primary, *(item.data for item in children)], package.session_id, "")

    def unpack_native(
        self,
        package: NativeSessionPackage,
        canonical_session: CanonicalSession,
        effective_cwd: str,
        options: ImportOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:

        """

        Install a session and its child sessions under new IDs in a local workspace, through the CLI when it is there.


        Parameters
        ----------
        package : NativeSessionPackage
            Native OpenCode payload extracted from a verified `.rehitch` archive.
        canonical_session : CanonicalSession
            Canonical session (unused beyond interface contract).
        effective_cwd : str
            Local Machine 2 workspace path every session is stored under.
        options : ImportOptions
            Import flags including `output_bundle_path`, `preserve_session_id`, and `allow_untested_cli`.
        journal : ITransactionJournal
            Transactional filesystem journal managing rollback cleanup.


        Returns
        -------
        WrittenTarget
            Locator of the imported session in `opencode.db`, or the written `.opencode.json` file with one more
            per child session where nothing was imported, target session ID, and exact OpenCode resume command.


        Raises
        ------
        CorruptSessionError
            When the primary OpenCode JSON payload is missing or malformed, a child session names a
            parent the bundle does not hold, or the session ID cannot be preserved.

        """

        del canonical_session
        primary_item = next((f for f in package.files if f.role == "native_primary"), None)
        if primary_item is None:
            raise CorruptSessionError("Native OpenCode bundle is missing its primary bundle.json.")

        target_session_id = choose_target_session_id(
            "opencode", package.session_id, preserve=options.preserve_session_id
        )
        bundle_path = (
            Path(options.output_bundle_path)
            if options.output_bundle_path
            else self._bundles_dir / f"{target_session_id}.opencode.json"
        )
        children = _child_items(package)
        family, renamed = _rewrite_family(
            [primary_item.data, *(item.data for item in children)], target_session_id, effective_cwd
        )
        paths = [bundle_path, *(child_bundle_path(bundle_path, number) for number in range(1, len(family)))]
        for path, (_, payload) in zip(paths, family, strict=True):
            journal.write_bytes_exclusive(str(path), payload)

        primary_path, sidecar_paths = str(bundle_path), tuple(str(path) for path in paths[1:])
        cli_version = self._cli_bridge.detect_version()
        if cli_version and options.output_bundle_path is None:
            _refuse_untested_version(cli_version, options.allow_untested_cli)
            if target_session_id == package.session_id:
                self._refuse_stored_session(target_session_id)
            # Registered first, because an import can store the session and still fail or time out. OpenCode deletes
            # the child sessions together with it.
            self._register_cli_rollback(target_session_id, journal)
            for path in paths:
                self._cli_bridge.import_bundle(path, effective_cwd)
            staged = [(path, session_id) for path, (session_id, _) in zip(paths, family, strict=True)]
            primary_path, sidecar_paths = _locate_import(self._effective_db(), self._cli_bridge, staged, self._config)
            resume_cmd = f"opencode -s {target_session_id}"
        else:
            resume_cmd = _import_commands(paths, effective_cwd, target_session_id)

        return WrittenTarget(
            target_harness="opencode",
            target_session_id=target_session_id,
            primary_path=primary_path,
            sidecar_paths=sidecar_paths,
            resume_command=resume_cmd,
            renamed_ids=renamed,
        )
