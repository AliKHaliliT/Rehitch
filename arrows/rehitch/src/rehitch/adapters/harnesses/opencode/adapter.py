import json
import uuid
from hashlib import sha256
from pathlib import Path

from rehitch.adapters.filesystem import resolve_paths
from rehitch.adapters.harnesses.opencode.cli_bridge import IOpenCodeCliBridge, SubprocessOpenCodeBridge
from rehitch.adapters.harnesses.opencode.db_reader import list_opencode_db_sessions, read_opencode_db_bundle
from rehitch.adapters.harnesses.opencode.domain_to_native import serialize_opencode_bundle
from rehitch.adapters.harnesses.opencode.native_to_domain import parse_opencode_bundle, read_opencode_bundle_file
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget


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
        if bdir.is_dir() and any(bdir.glob("*.opencode.json")):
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
        descriptors = list_opencode_db_sessions(db_path, cwd_filter=cwd_filter)
        seen_ids = {d.session_id for d in descriptors}

        bdir = self._effective_bundles_dir()
        if bdir.is_dir():
            for bundle_file in sorted(bdir.glob("*.opencode.json")):
                try:
                    parsed = read_opencode_bundle_file(bundle_file, self._config.max_source_bytes)
                except CorruptSessionError:
                    continue
                if parsed.session_id in seen_ids:
                    continue
                if cwd_filter and parsed.cwd != cwd_filter:
                    continue
                descriptors.append(
                    SessionDescriptor(
                        session_id=parsed.session_id,
                        harness="opencode",
                        source_path=str(bundle_file),
                        cwd=parsed.cwd,
                        title=parsed.title,
                        primary_model=parsed.primary_model,
                        started_at=parsed.started_at,
                        updated_at=parsed.updated_at,
                        byte_size=bundle_file.stat().st_size,
                        is_subagent=False,
                    )
                )

        descriptors.sort(key=lambda d: d.updated_at or "", reverse=True)
        return descriptors

    def owns_path(self, path: str) -> bool:

        """

        Determine whether `path` refers to an OpenCode bundle JSON file or `opencode.db#id` locator.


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

        if "#ses_" in path or path.endswith("opencode.db"):
            return True
        p = Path(path)
        if p.name.endswith(".opencode.json") or (p.suffix == ".json" and "opencode" in p.name):
            return True
        if p.is_file() and p.suffix == ".json":
            try:
                head = p.read_text(encoding="utf-8", errors="replace")[:512]
                return '"info"' in head and '"messages"' in head
            except OSError:
                return False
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
        CorruptSessionError
            When the target session cannot be found or parsed safely.

        """

        if "#" in path_or_id:
            db_part, sid = path_or_id.split("#", 1)
            db_file = Path(db_part)
            bundle, children = read_opencode_db_bundle(db_file, sid, self._config.max_records)
            digest = sha256(json.dumps(bundle, sort_keys=True).encode("utf-8")).hexdigest()
            return parse_opencode_bundle(bundle, path_or_id, digest, children)

        p = Path(path_or_id)
        if p.is_file():
            return read_opencode_bundle_file(p, self._config.max_source_bytes)

        for desc in self.list_sessions():
            if desc.session_id == path_or_id or desc.session_id.startswith(path_or_id):
                if "#" in desc.source_path:
                    return self.read_session(desc.source_path)
                return read_opencode_bundle_file(Path(desc.source_path), self._config.max_source_bytes)

        raise CorruptSessionError(f"OpenCode session not found: {path_or_id}")

    def write_session(
        self,
        session: CanonicalSession,
        origin: OriginStamp,
        options: TransferOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:

        """

        Write a validated OpenCode 2.0 JSON bundle and optionally register it via `opencode session import`.


        Parameters
        ----------
        session : CanonicalSession
            Window-fitted canonical timeline ready for OpenCode emission.
        origin : OriginStamp
            Current transfer origin provenance header.
        options : TransferOptions
            Transfer flags including `output_bundle_path`.
        journal : ITransactionJournal
            Atomic journal tracking bundle files for commit or rollback.


        Returns
        -------
        WrittenTarget
            Primary verified file path and exact OpenCode resume command.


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

        cli_version = self._cli_bridge.detect_version()
        if cli_version and options.output_bundle_path is None:
            self._cli_bridge.import_bundle(bundle_path)
            exported_text = self._cli_bridge.export_bundle(target_session_id)
            journal.replace_bytes_with_backup(str(bundle_path), exported_text.encode("utf-8"))
            resume_cmd = f"opencode -s {target_session_id}"
        else:
            resume_cmd = self.resume_command(target_session_id, str(bundle_path))

        return WrittenTarget(
            target_harness="opencode",
            target_session_id=target_session_id,
            primary_path=str(bundle_path),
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

        if cwd and cwd.endswith(".json"):
            return f"opencode session import --standalone {cwd} && opencode -s {target_session_id}"
        return f"opencode -s {target_session_id}"
