import json
from collections.abc import Mapping
from pathlib import Path

from rehitch.adapters.filesystem import is_safe_file_name, read_bounded_bytes, resolve_paths
from rehitch.adapters.harnesses.opencode.adapter import _OPENCODE_2_0_RE, _quote_shell_arg
from rehitch.adapters.harnesses.opencode.cli_bridge import (
    IOpenCodeCliBridge,
    SubprocessOpenCodeBridge,
)
from rehitch.adapters.harnesses.opencode.db_reader import read_opencode_db_bundle
from rehitch.core.config import RehitchConfig
from rehitch.core.json_text import load_json
from rehitch.domain.exceptions import (
    CorruptSessionError,
    SessionNotFoundError,
    TargetConflictError,
    UnsupportedVersionError,
)
from rehitch.domain.interfaces import INativeSessionPacker, ITransactionJournal
from rehitch.domain.schemas.bundles import (
    ImportOptions,
    NativePayloadFile,
    NativeSessionPackage,
)
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.transfers import WrittenTarget
from rehitch.services.bundles import choose_target_session_id


def _rewrite_opencode_info(info: Mapping[str, object], target_session_id: str, effective_cwd: str) -> dict[str, object]:
    # OpenCode lets the last matching rule win, and the rules of a session come after the user's own.
    dropped = {"parentID", "parent_id", "permission", "permissions"}
    return {
        **{key: value for key, value in info.items() if key not in dropped},
        "id": target_session_id,
        "directory": effective_cwd,
        "location": {"type": "directory", "path": effective_cwd},
    }


def _rewrite_opencode_bundle_json(
    raw_bytes: bytes,
    target_session_id: str,
    effective_cwd: str,
) -> bytes:
    try:
        loaded = load_json(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CorruptSessionError(f"Malformed OpenCode native bundle JSON: {exc}") from exc
    if not isinstance(loaded, Mapping) or not isinstance(loaded.get("info"), Mapping):
        raise CorruptSessionError("OpenCode native bundle missing required 'info' object.")

    updated = dict(loaded)
    updated["info"] = _rewrite_opencode_info(updated["info"], target_session_id, effective_cwd)

    raw_messages = updated.get("messages")
    if isinstance(raw_messages, list):
        new_messages: list[object] = []
        for entry in raw_messages:
            if not isinstance(entry, Mapping):
                new_messages.append(entry)
                continue
            msg_copy = dict(entry)
            if isinstance(msg_copy.get("info"), Mapping):
                m_info = dict(msg_copy["info"])
                m_info["sessionID"] = target_session_id
                msg_copy["info"] = m_info
            parts = msg_copy.get("parts")
            if isinstance(parts, list):
                new_parts: list[object] = []
                for part in parts:
                    if isinstance(part, Mapping) and "sessionID" in part:
                        p_copy = dict(part)
                        p_copy["sessionID"] = target_session_id
                        new_parts.append(p_copy)
                    else:
                        new_parts.append(part)
                msg_copy["parts"] = new_parts
            new_messages.append(msg_copy)
        updated["messages"] = new_messages

    return (json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode("utf-8", "backslashreplace")


class OpenCodeNativePacker(INativeSessionPacker):

    """

    Native OpenCode v2 JSON bundle packer preserving provider parts and remapping workspace paths.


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
            Memory flag (OpenCode has no native separate memory file store).


        Returns
        -------
        package : NativeSessionPackage | None
            Captured native OpenCode JSON payload, or `None` when the stored session has child sessions.


        Raises
        ------
        None.

        """

        del include_memories
        candidate = Path(source_path)
        if candidate.is_file():
            raw_bytes, _ = read_bounded_bytes(
                candidate,
                max_source_bytes=self._config.max_source_bytes,
                reject_symlink=True,
            )
            file_name = candidate.name
        elif "#" in source_path:
            db_part, sid = source_path.rsplit("#", 1)
            bundle, children = read_opencode_db_bundle(
                Path(db_part),
                sid,
                self._config.max_records,
                max_source_bytes=self._config.max_source_bytes,
            )
            if children:
                # A child is a session of its own, and a native import that restores only its parent fails its read-back.
                return None
            raw_bytes = (json.dumps(bundle, ensure_ascii=False, indent=2) + "\n").encode("utf-8", "backslashreplace")
            file_name = f"{sid}.opencode.json"
        else:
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
            ),
        )

    def _refuse_stored_session(self, session_id: str) -> None:
        # Rollback deletes the session by id, so an id the store already holds must never get that far.
        db_path = self._db_path if self._db_path is not None else resolve_paths().opencode_db_path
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

    def unpack_native(
        self,
        package: NativeSessionPackage,
        canonical_session: CanonicalSession,
        effective_cwd: str,
        options: ImportOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:

        """

        Install a native OpenCode JSON bundle with remapped workspace directory and optional CLI import.


        Parameters
        ----------
        package : NativeSessionPackage
            Native OpenCode payload extracted from a verified `.rehitch` archive.
        canonical_session : CanonicalSession
            Canonical session (unused beyond interface contract).
        effective_cwd : str
            Local Machine 2 workspace path written into `info.directory` and `info.location`.
        options : ImportOptions
            Import flags including `output_bundle_path`, `preserve_session_id`, and `allow_untested_cli`.
        journal : ITransactionJournal
            Transactional filesystem journal managing rollback cleanup.


        Returns
        -------
        WrittenTarget
            Written `.opencode.json` path, target session ID, and exact OpenCode resume command.


        Raises
        ------
        CorruptSessionError
            When the primary OpenCode JSON payload is missing or malformed, or the session ID
            cannot be preserved.
        UnsupportedVersionError
            When a detected OpenCode CLI sits outside tested `2.0.x` without override or `--output-bundle`.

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
        rewritten = _rewrite_opencode_bundle_json(primary_item.data, target_session_id, effective_cwd)
        journal.write_bytes_exclusive(str(bundle_path), rewritten)

        cli_version = self._cli_bridge.detect_version()
        if cli_version and options.output_bundle_path is None:
            if _OPENCODE_2_0_RE.search(cli_version) is None and not options.allow_untested_cli:
                raise UnsupportedVersionError(
                    f"Detected OpenCode CLI version '{cli_version}' is outside tested 2.0.x; "
                    "pass --output-bundle for offline export or --allow-untested-cli to import anyway."
                )
            if target_session_id == package.session_id:
                self._refuse_stored_session(target_session_id)
            # Registered first, because an import can store the session and still fail or time out.
            self._register_cli_rollback(target_session_id, journal)
            self._cli_bridge.import_bundle(bundle_path)
            exported_text = self._cli_bridge.export_bundle(target_session_id)
            bundle_path.write_bytes(exported_text.encode("utf-8"))
            resume_cmd = f"opencode -s {target_session_id}"
        else:
            quoted = _quote_shell_arg(str(bundle_path))
            resume_cmd = f"opencode session import --standalone {quoted} && opencode -s {target_session_id}"

        return WrittenTarget(
            target_harness="opencode",
            target_session_id=target_session_id,
            primary_path=str(bundle_path),
            sidecar_paths=(),
            resume_command=resume_cmd,
        )
