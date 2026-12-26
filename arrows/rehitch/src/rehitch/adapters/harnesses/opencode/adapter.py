import json
import os
import re
import shlex
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

from rehitch.adapters.filesystem import paths_match, read_bounded_bytes, resolve_paths
from rehitch.adapters.harnesses.opencode.cli_bridge import IOpenCodeCliBridge, SubprocessOpenCodeBridge
from rehitch.adapters.harnesses.opencode.db_reader import list_opencode_db_sessions, read_opencode_db_bundle
from rehitch.adapters.harnesses.opencode.domain_to_native import serialize_opencode_bundle
from rehitch.adapters.harnesses.opencode.native_to_domain import parse_opencode_bundle, read_opencode_bundle_file
from rehitch.adapters.harnesses.opencode.timestamps import epoch_ms_to_iso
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

SUPPORTED_OPENCODE_VERSIONS = "2.1.x through 2.6.x"
_SUPPORTED_VERSION_RE = re.compile(r"(?<![\d.])2\.[1-6]\.\d+(?!\d)")


def _quote_shell_arg(path_str: str) -> str:
    if os.name == "nt":
        escaped = path_str.replace('"', '\\"')
        return f'"{escaped}"' if any(c in path_str for c in " \t&^|<>") else path_str
    return shlex.quote(path_str)


def _import_commands(bundle_paths: Sequence[Path], directory: str, session_id: str) -> str:
    folder = _quote_shell_arg(directory)
    steps = [
        f"opencode session import --standalone --directory {folder} {_quote_shell_arg(str(path))}" for path in bundle_paths
    ]
    return " && ".join([*steps, f"opencode -s {session_id}"])


def _locate_import(
    db_path: Path,
    bridge: IOpenCodeCliBridge,
    staged: Sequence[tuple[Path, str]],
    config: RehitchConfig,
) -> tuple[str, tuple[str, ...]]:
    paths, session_ids = [path for path, _ in staged], [session_id for _, session_id in staged]
    try:
        _, descendants = read_opencode_db_bundle(
            db_path, session_ids[0], config.max_records, max_source_bytes=config.max_source_bytes
        )
        held = {session_ids[0], *(child_id for child_id, _ in descendants)}
    except (CorruptSessionError, SessionNotFoundError):
        held = set()
    if held.issuperset(session_ids):
        # A copy that stays behind would show a session the user has since deleted, with everything said in it.
        for path in paths:
            path.unlink()
        return f"{db_path}#{session_ids[0]}", ()
    # OpenCode keeps its database elsewhere, so what it holds is only seen through its export.
    for path, session_id in staged:
        path.write_bytes(bridge.export_bundle(session_id).encode("utf-8"))
    return str(paths[0]), tuple(str(path) for path in paths[1:])


def _refuse_untested_version(cli_version: str, allow_untested_cli: bool) -> None:
    if _SUPPORTED_VERSION_RE.search(cli_version) is None and not allow_untested_cli:
        raise UnsupportedVersionError(
            f"Detected OpenCode CLI version '{cli_version}' is outside tested {SUPPORTED_OPENCODE_VERSIONS}; "
            "pass --output-bundle for offline export or --allow-untested-cli to import anyway."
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


def _quick_bundle_descriptor(
    bundle_file: Path,
    max_source_bytes: int,
) -> SessionDescriptor | None:
    try:
        raw_bytes, _ = read_bounded_bytes(bundle_file, max_source_bytes=max_source_bytes)
        loaded = load_json(raw_bytes.decode("utf-8"))
    except (CorruptSessionError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(loaded, dict):
        return None
    info = loaded.get("info")
    messages = loaded.get("messages")
    if not isinstance(info, dict) or not isinstance(messages, list):
        return None
    session_id = str(info.get("id") or bundle_file.stem)
    loc = info.get("location")
    folder = (loc.get("directory") or loc.get("path")) if isinstance(loc, dict) else None
    cwd = folder if isinstance(folder, str) else None
    if cwd is None and isinstance(info.get("directory"), str):
        cwd = str(info["directory"])
    parent = info.get("parentID")
    parent_id = parent if isinstance(parent, str) and parent else None
    title = str(info["title"]).strip() if isinstance(info.get("title"), str) and info["title"].strip() else None
    raw_time = info.get("time")
    t_info = raw_time if isinstance(raw_time, dict) else {}
    created = t_info.get("created")
    updated = t_info.get("updated") or created
    started_at = epoch_ms_to_iso(created)
    updated_at = epoch_ms_to_iso(updated) or started_at
    try:
        size = bundle_file.stat().st_size
    except OSError:
        size = len(raw_bytes)
    return SessionDescriptor(
        session_id=session_id,
        harness="opencode",
        source_path=str(bundle_file),
        cwd=cwd,
        title=title,
        started_at=started_at,
        updated_at=updated_at,
        byte_size=size,
        is_subagent=parent_id is not None,
        parent_session_id=parent_id,
    )


class OpenCodeAdapter(IHarnessAdapter):

    """

    Bidirectional OpenCode adapter supporting read-only SQLite reading and standalone bundle transfers.


    Usage
    -----
    Point at `opencode.db` and a bundle output directory (or omit for host defaults);
    reads open SQLite read-only and writes emit validated v2 JSON bundles.
    ```python
    from rehitch.adapters.harnesses.opencode import OpenCodeAdapter

    adapter = OpenCodeAdapter()
    sessions = adapter.list_sessions()
    ```

    """

    def __init__(
        self,
        opencode_db_path: Path | None = None,
        bundles_dir: Path | None = None,
        config: RehitchConfig | None = None,
        cli_bridge: IOpenCodeCliBridge | None = None,
    ) -> None:

        """

        Configure OpenCode database location, bundle directory, limits, and CLI bridge.


        Parameters
        ----------
        opencode_db_path : Path | None
            Explicit `opencode.db` path; defaults to `resolve_paths().opencode_db_path`.
        bundles_dir : Path | None
            Directory storing generated standalone `.opencode.json` bundles.
        config : RehitchConfig | None
            Runtime byte bounds and default token budget configuration.
        cli_bridge : IOpenCodeCliBridge | None
            Optional CLI wrapper used for `opencode session import/export --standalone`.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._db_path = opencode_db_path
        self._bundles_dir = bundles_dir
        self._config = config or RehitchConfig()
        self._cli_bridge = cli_bridge or SubprocessOpenCodeBridge()

    def _effective_db(self) -> Path:
        return self._db_path if self._db_path is not None else resolve_paths().opencode_db_path

    def _effective_bundles_dir(self) -> Path:
        if self._bundles_dir is not None:
            return self._bundles_dir
        return resolve_paths().rehitch_data_dir / "bundles"

    def harness_id(self) -> HarnessId:

        """

        Return `"opencode"` as this adapter's canonical identifier.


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

    def detect_installation(self) -> tuple[bool, str]:

        """

        Check whether `opencode` CLI, `opencode.db`, or stored bundles exist locally.


        Parameters
        ----------
        None.


        Returns
        -------
        status : tuple[bool, str]
            Availability boolean and CLI version or local database status.


        Raises
        ------
        None.

        """

        version = self._cli_bridge.detect_version()
        if version:
            return True, version
        db_path = self._effective_db()
        if db_path.is_file():
            return True, "local database present"
        bdir = self._effective_bundles_dir()
        if bdir.is_dir() and any(bdir.glob("*.json")):
            return True, "standalone bundles present"
        return False, "not installed"

    def default_token_budget(self) -> int:

        """

        Return the configured default context budget for OpenCode transfers.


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

        return self._config.budget_for("opencode")

    def list_sessions(self, cwd_filter: str | None = None) -> list[SessionDescriptor]:

        """

        List OpenCode sessions from `opencode.db` and generated standalone bundles.


        Parameters
        ----------
        cwd_filter : str | None
            Optional workspace directory restriction.


        Returns
        -------
        descriptors : list[SessionDescriptor]
            Discovered OpenCode session metadata descriptors ordered newest first.


        Raises
        ------
        None.

        """

        db_path = self._effective_db()
        descriptors = list_opencode_db_sessions(
            db_path,
            cwd_filter=cwd_filter,
            max_source_bytes=self._config.max_source_bytes,
        )
        seen_ids = {d.session_id for d in descriptors}

        bdir = self._effective_bundles_dir()
        if bdir.is_dir():
            for bundle_file in sorted(bdir.glob("*.json")):
                desc = _quick_bundle_descriptor(bundle_file, self._config.max_source_bytes)
                if desc is None or desc.session_id in seen_ids:
                    continue
                if cwd_filter is not None and not paths_match(desc.cwd, cwd_filter):
                    continue
                descriptors.append(desc)
                seen_ids.add(desc.session_id)

        descriptors.sort(key=lambda d: _timestamp_epoch(d.updated_at), reverse=True)
        return descriptors

    def owns_path(self, path: str) -> bool:

        """

        Determine whether `path` refers to an OpenCode bundle JSON file or `opencode.db#<id>` locator.


        Parameters
        ----------
        path : str
            Path or DB locator string.


        Returns
        -------
        owned : bool
            `True` when `path` is owned by OpenCode storage.


        Raises
        ------
        None.

        """

        p = Path(path)
        if not p.is_file() and "#" in path:
            db_part, sid = path.rsplit("#", 1)
            if sid.strip() and Path(db_part).is_file() and db_part.endswith(".db"):
                return True
            return False
        if not p.is_file():
            return False
        if p.name.endswith(".opencode.json") or (p.suffix == ".json" and "opencode" in p.name):
            return True
        if p.suffix == ".json":
            return _quick_bundle_descriptor(p, self._config.max_source_bytes) is not None
        return False

    def read_session(self, path_or_id: str) -> CanonicalSession:

        """

        Read an OpenCode session from a `.json` bundle or read-only `opencode.db` table.


        Parameters
        ----------
        path_or_id : str
            Bundle file path, `opencode.db#<session_id>` locator, or session ID prefix.


        Returns
        -------
        CanonicalSession
            Complete canonical session with provenance, reasoning, tools, switches, and subagents.


        Raises
        ------
        SessionNotFoundError
            When no matching session ID or locator exists locally.

        """

        p = Path(path_or_id)
        if p.is_file():
            return read_opencode_bundle_file(p, self._config.max_source_bytes)

        if "#" in path_or_id:
            db_part, sid = path_or_id.rsplit("#", 1)
            db_file = Path(db_part)
            bundle, children = read_opencode_db_bundle(
                db_file,
                sid,
                self._config.max_records,
                max_source_bytes=self._config.max_source_bytes,
            )
            digest = sha256(json.dumps(bundle, sort_keys=True).encode("utf-8")).hexdigest()
            return parse_opencode_bundle(bundle, path_or_id, digest, children)

        all_descs = self.list_sessions()
        exact = [d for d in all_descs if d.session_id == path_or_id]
        matched = exact[0] if exact else next(
            (d for d in all_descs if d.session_id.startswith(path_or_id)),
            None,
        )
        if matched is not None:
            if not Path(matched.source_path).is_file() and "#" in matched.source_path:
                return self.read_session(matched.source_path)
            return read_opencode_bundle_file(Path(matched.source_path), self._config.max_source_bytes)

        raise SessionNotFoundError(f"OpenCode session not found: {path_or_id}")

    def _register_cli_rollback(self, target_session_id: str, journal: ITransactionJournal) -> None:
        delete_fn = getattr(self._cli_bridge, "delete_session", None)
        if callable(delete_fn):
            def _cleanup() -> None:
                delete_fn(target_session_id)

            journal.register_cleanup(_cleanup)

    def write_session(
        self,
        session: CanonicalSession,
        origin: OriginStamp,
        options: TransferOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:

        """

        Write a validated OpenCode 2.x JSON bundle and optionally register it via `opencode session import`.


        Parameters
        ----------
        session : CanonicalSession
            Window-fitted canonical timeline ready for OpenCode emission.
        origin : OriginStamp
            Current transfer origin provenance header.
        options : TransferOptions
            Transfer flags including `output_bundle_path` and `allow_untested_cli`.
        journal : ITransactionJournal
            Atomic journal tracking bundle files and CLI rollback cleanup.


        Returns
        -------
        WrittenTarget
            Locator of the imported session in `opencode.db`, or the bundle file where nothing was imported, and
            the exact OpenCode resume command.


        Raises
        ------
        None.

        """

        target_session_id = f"ses_{uuid.uuid4().hex[:24]}"
        effective_cwd = options.cwd_override or session.cwd or str(Path.cwd())
        bundle_path = (
            Path(options.output_bundle_path)
            if options.output_bundle_path
            else self._effective_bundles_dir() / f"{target_session_id}.opencode.json"
        )
        bundle_bytes = serialize_opencode_bundle(
            session=session,
            origin=origin,
            target_session_id=target_session_id,
            effective_cwd=effective_cwd,
        )
        journal.write_bytes_exclusive(str(bundle_path), bundle_bytes)

        primary_path = str(bundle_path)
        cli_version = self._cli_bridge.detect_version()
        if cli_version and options.output_bundle_path is None:
            _refuse_untested_version(cli_version, options.allow_untested_cli)
            # Registered first, because an import can store the session and still fail or time out.
            self._register_cli_rollback(target_session_id, journal)
            self._cli_bridge.import_bundle(bundle_path, effective_cwd)
            staged = [(bundle_path, target_session_id)]
            primary_path, _ = _locate_import(self._effective_db(), self._cli_bridge, staged, self._config)
            resume_cmd = f"opencode -s {target_session_id}"
        else:
            resume_cmd = _import_commands([bundle_path], effective_cwd, target_session_id)

        return WrittenTarget(
            target_harness="opencode",
            target_session_id=target_session_id,
            primary_path=primary_path,
            sidecar_paths=(),
            resume_command=resume_cmd,
        )

    def resume_command(self, target_session_id: str, cwd: str | None) -> str:

        """

        Render the exact command required to import (if standalone) and resume an OpenCode session.


        Parameters
        ----------
        target_session_id : str
            Target `ses_...` OpenCode session identifier.
        cwd : str | None
            Bundle path when offline standalone mode is used, or workspace path.


        Returns
        -------
        command : str
            Exact shell command resuming the OpenCode session.


        Raises
        ------
        None.

        """

        if cwd and (cwd.endswith(".json") or Path(cwd).is_file()):
            quoted = _quote_shell_arg(cwd)
            return f"opencode session import --standalone {quoted} && opencode -s {target_session_id}"
        return f"opencode -s {target_session_id}"
