from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from rehitch.adapters.bundles import (
    AntigravityNativePacker,
    ClaudeNativePacker,
    CodexNativePacker,
    LocalWorkspaceResolver,
    OpenCodeNativePacker,
    ZipBundleArchiveStore,
)
from rehitch.adapters.catalog import SqliteCatalogStore
from rehitch.adapters.filesystem import FileTransactionJournal, RehitchPaths, resolve_paths
from rehitch.adapters.harnesses.antigravity import AntigravityAdapter, AntigravityCopyKeeper
from rehitch.adapters.harnesses.claude import ClaudeAdapter, ClaudeCopyKeeper
from rehitch.adapters.harnesses.codex import CodexAdapter, CodexCopyKeeper
from rehitch.adapters.harnesses.opencode import OpenCodeAdapter, OpenCodeCopyKeeper
from rehitch.adapters.registry import HarnessRegistry
from rehitch.adapters.skills import RehitchSkillInstaller
from rehitch.adapters.upkeep import FolderUpkeepStore
from rehitch.core.config import SETTINGS_FILE_NAME, RehitchConfig, load_settings
from rehitch.domain.exceptions import RehitchError
from rehitch.domain.interfaces import (
    IBundleArchiveStore,
    ICatalogStore,
    ICopyKeeper,
    IHarnessAdapter,
    INativeSessionPacker,
    ISkillInstaller,
    IWorkspaceResolver,
)
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.facade.engine.engine import RehitchEngine
from rehitch.services.bundles import BundleService
from rehitch.services.catalog import CatalogService
from rehitch.services.transfer import TransferService
from rehitch.services.upkeep import CopyService


def _resolve_version() -> str:
    try:
        return version("rehitch")
    except PackageNotFoundError:
        return "0.0.1"


class RehitchEngineBuilder:

    """

    Guarded fluent builder assembling a `RehitchEngine` from real or custom injected ports.


    Usage
    -----
    Every injected implementation is validated against its port Protocol at wiring
    time so misconfigurations fail at build rather than mid-transfer. Omitted ports
    fall back to the cross-platform local defaults resolved at `build()` time.
    ```python
    from rehitch import RehitchConfig, RehitchEngineBuilder

    engine = (
        RehitchEngineBuilder()
        .with_config(RehitchConfig())
        .with_entry_points(False)
        .build()
    )
    ```

    """

    def __init__(self) -> None:

        """

        Initialize an unconfigured builder resolving defaults lazily on `build()`.


        Parameters
        ----------
        None.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._config: RehitchConfig | None = None
        self._paths: RehitchPaths | None = None
        self._custom_adapters: dict[HarnessId, IHarnessAdapter] = {}
        self._custom_packers: dict[HarnessId, INativeSessionPacker] = {}
        self._custom_keepers: dict[HarnessId, ICopyKeeper] = {}
        self._catalog_store: ICatalogStore | None = None
        self._skill_installer: ISkillInstaller | None = None
        self._bundle_store: IBundleArchiveStore | None = None
        self._workspace_resolver: IWorkspaceResolver | None = None
        self._load_entry_points = True

    def with_config(self, config: RehitchConfig) -> RehitchEngineBuilder:

        """

        Override runtime file bounds and per-harness default token budgets.


        Parameters
        ----------
        config : RehitchConfig
            Configuration instance bound into the constructed engine.


        Returns
        -------
        RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        TypeError
            If `config` is not a `RehitchConfig`.

        """

        if not isinstance(config, RehitchConfig):
            raise TypeError(f"config must be a RehitchConfig. Received: {config} with type {type(config)}")
        self._config = config
        return self

    def with_paths(self, paths: RehitchPaths) -> RehitchEngineBuilder:

        """

        Bind explicit filesystem store paths instead of reading host environment variables.


        Parameters
        ----------
        paths : RehitchPaths
            Resolved paths for all four harnesses and `rehitch` data storage.


        Returns
        -------
        RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        TypeError
            If `paths` is not a `RehitchPaths`.

        """

        if not isinstance(paths, RehitchPaths):
            raise TypeError(f"paths must be a RehitchPaths. Received: {paths} with type {type(paths)}")
        self._paths = paths
        return self

    def with_adapter(self, adapter: IHarnessAdapter) -> RehitchEngineBuilder:

        """

        Register or replace the adapter bound for `adapter.harness_id()`.


        Parameters
        ----------
        adapter : IHarnessAdapter
            Custom or test harness adapter instance.


        Returns
        -------
        RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        TypeError
            If `adapter` does not implement `IHarnessAdapter`.

        """

        if not isinstance(adapter, IHarnessAdapter):
            raise TypeError(f"adapter must implement IHarnessAdapter. Received: {adapter} with type {type(adapter)}")
        self._custom_adapters[adapter.harness_id()] = adapter
        return self

    def with_catalog_store(self, store: ICatalogStore) -> RehitchEngineBuilder:

        """

        Override the SQLite catalog persistence backend with a custom store.


        Parameters
        ----------
        store : ICatalogStore
            Catalog persistence port implementation.


        Returns
        -------
        RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        TypeError
            If `store` does not implement `ICatalogStore`.

        """

        if not isinstance(store, ICatalogStore):
            raise TypeError(f"store must implement ICatalogStore. Received: {store} with type {type(store)}")
        self._catalog_store = store
        return self

    def with_skill_installer(self, installer: ISkillInstaller) -> RehitchEngineBuilder:

        """

        Override the `/rehitch` multi-harness skill installer implementation.


        Parameters
        ----------
        installer : ISkillInstaller
            Skill installer port implementation.


        Returns
        -------
        RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        TypeError
            If `installer` does not implement `ISkillInstaller`.

        """

        if not isinstance(installer, ISkillInstaller):
            raise TypeError(
                f"installer must implement ISkillInstaller. Received: {installer} with type {type(installer)}"
            )
        self._skill_installer = installer
        return self

    def with_bundle_store(self, store: IBundleArchiveStore) -> RehitchEngineBuilder:

        """

        Override the portable `.rehitch` archive store implementation.


        Parameters
        ----------
        store : IBundleArchiveStore
            Bundle archive reader and writer port implementation.


        Returns
        -------
        RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        TypeError
            If `store` does not implement `IBundleArchiveStore`.

        """

        if not isinstance(store, IBundleArchiveStore):
            raise TypeError(
                f"store must implement IBundleArchiveStore. Received: {store} with type {type(store)}"
            )
        self._bundle_store = store
        return self

    def with_workspace_resolver(self, resolver: IWorkspaceResolver) -> RehitchEngineBuilder:

        """

        Override the workspace and git metadata resolver port.


        Parameters
        ----------
        resolver : IWorkspaceResolver
            Workspace inspection and path-normalization port implementation.


        Returns
        -------
        RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        TypeError
            If `resolver` does not implement `IWorkspaceResolver`.

        """

        if not isinstance(resolver, IWorkspaceResolver):
            raise TypeError(
                f"resolver must implement IWorkspaceResolver. Received: {resolver} with type {type(resolver)}"
            )
        self._workspace_resolver = resolver
        return self

    def with_native_packer(self, packer: INativeSessionPacker) -> RehitchEngineBuilder:

        """

        Register or replace the native raw session packer bound for `packer.harness_id()`.


        Parameters
        ----------
        packer : INativeSessionPacker
            Native harness file packer port implementation.


        Returns
        -------
        RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        TypeError
            If `packer` does not implement `INativeSessionPacker`.

        """

        if not isinstance(packer, INativeSessionPacker):
            raise TypeError(
                f"packer must implement INativeSessionPacker. Received: {packer} with type {type(packer)}"
            )
        self._custom_packers[packer.harness_id()] = packer
        return self

    def with_copy_keeper(self, keeper: ICopyKeeper) -> RehitchEngineBuilder:

        """

        Register or replace what removes a replaced copy from the store of `keeper.harness_id()`.


        Parameters
        ----------
        keeper : ICopyKeeper
            Copy keeper port implementation.


        Returns
        -------
        RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        TypeError
            If `keeper` does not implement `ICopyKeeper`.

        """

        if not isinstance(keeper, ICopyKeeper):
            raise TypeError(f"keeper must implement ICopyKeeper. Received: {keeper} with type {type(keeper)}")
        self._custom_keepers[keeper.harness_id()] = keeper
        return self

    def with_entry_points(self, enabled: bool) -> RehitchEngineBuilder:

        """

        Control whether Python entry-point harness plugins are loaded on `build()`.


        Parameters
        ----------
        enabled : bool
            Set `False` to restrict built-in or explicitly registered adapters only.


        Returns
        -------
        RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        TypeError
            If `enabled` is not a `bool`.

        """

        if not isinstance(enabled, bool):
            raise TypeError(f"enabled must be a bool. Received: {enabled} with type {type(enabled)}")
        self._load_entry_points = enabled
        return self

    @staticmethod
    def _read_settings(path: Path) -> RehitchConfig:
        try:
            return load_settings(path)
        except ValueError as exc:
            raise RehitchError(str(exc)) from exc

    def build(self) -> RehitchEngine:

        """

        Resolve configured paths, wire adapters and services, and return a ready `RehitchEngine`.


        Parameters
        ----------
        None.


        Returns
        -------
        RehitchEngine
            Ready-to-run synchronous facade engine.


        Raises
        ------
        None.

        """

        paths = self._paths if self._paths is not None else resolve_paths()
        config = self._config or self._read_settings(paths.rehitch_data_dir / SETTINGS_FILE_NAME)

        registry = HarnessRegistry()
        registry.register(ClaudeAdapter(claude_home=paths.claude_home, config=config))
        registry.register(CodexAdapter(codex_home=paths.codex_home, config=config))
        registry.register(
            AntigravityAdapter(
                antigravity_cli_home=paths.antigravity_cli_home,
                antigravity_home=paths.antigravity_home,
                config=config,
            )
        )
        registry.register(
            OpenCodeAdapter(
                opencode_db_path=paths.opencode_db_path,
                bundles_dir=paths.rehitch_data_dir / "bundles",
                config=config,
            )
        )
        if self._load_entry_points:
            registry.load_entry_points()
        for custom in self._custom_adapters.values():
            registry.register(custom)

        adapters = registry.as_mapping()
        catalog_store = self._catalog_store or SqliteCatalogStore(paths.rehitch_data_dir / "catalog.db")
        skill_installer = self._skill_installer or RehitchSkillInstaller(paths=paths)
        bundle_store = self._bundle_store or ZipBundleArchiveStore(config=config)
        workspace_resolver = self._workspace_resolver or LocalWorkspaceResolver()
        archive_dir = paths.rehitch_data_dir / "archives"

        packers: dict[HarnessId, INativeSessionPacker] = {
            "claude": ClaudeNativePacker(claude_home=paths.claude_home, config=config),
            "codex": CodexNativePacker(codex_home=paths.codex_home, config=config),
            "antigravity": AntigravityNativePacker(
                antigravity_cli_home=paths.antigravity_cli_home,
                antigravity_home=paths.antigravity_home,
                config=config,
            ),
            "opencode": OpenCodeNativePacker(
                bundles_dir=paths.rehitch_data_dir / "bundles",
                config=config,
                opencode_db_path=paths.opencode_db_path,
            ),
        }
        packers.update(self._custom_packers)

        catalog_service = CatalogService(catalog_store, tuple(adapters.values()))
        transfer_service = TransferService(
            adapters=adapters,
            config=config,
            journal_factory=lambda: FileTransactionJournal(archive_dir),
        )
        bundle_service = BundleService(
            adapters=adapters,
            transfer_service=transfer_service,
            bundle_store=bundle_store,
            native_packers=packers,
            workspace_resolver=workspace_resolver,
            config=config,
            journal_factory=lambda: FileTransactionJournal(archive_dir),
            rehitch_version=_resolve_version(),
        )
        keepers: dict[HarnessId, ICopyKeeper] = {
            "claude": ClaudeCopyKeeper(paths.claude_home),
            "codex": CodexCopyKeeper(paths.codex_home),
            "antigravity": AntigravityCopyKeeper(paths.antigravity_cli_home, paths.antigravity_home),
            "opencode": OpenCodeCopyKeeper(paths.opencode_db_path, paths.rehitch_data_dir / "bundles"),
        }
        keepers.update(self._custom_keepers)
        copy_service = CopyService(
            adapters=adapters,
            keepers=keepers,
            store=FolderUpkeepStore(paths.rehitch_data_dir),
            bundle_service=bundle_service,
            bundle_store=bundle_store,
            config=config,
        )
        store_paths: dict[HarnessId, str] = {
            "claude": str(paths.claude_home),
            "codex": str(paths.codex_home),
            "antigravity": f"{paths.antigravity_cli_home} | {paths.antigravity_home}",
            "opencode": str(paths.opencode_db_path),
        }
        return RehitchEngine(
            config=config,
            adapters=adapters,
            store_paths=store_paths,
            catalog_store=catalog_store,
            catalog_service=catalog_service,
            transfer_service=transfer_service,
            bundle_service=bundle_service,
            copy_service=copy_service,
            skill_installer=skill_installer,
        )
