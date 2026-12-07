from rehitch.adapters.catalog import SqliteCatalogStore
from rehitch.adapters.filesystem import FileTransactionJournal, RehitchPaths, resolve_paths
from rehitch.adapters.harnesses.antigravity import AntigravityAdapter
from rehitch.adapters.harnesses.claude import ClaudeAdapter
from rehitch.adapters.harnesses.codex import CodexAdapter
from rehitch.adapters.harnesses.opencode import OpenCodeAdapter
from rehitch.adapters.registry import HarnessRegistry
from rehitch.adapters.skills import RehitchSkillInstaller
from rehitch.core.config import RehitchConfig
from rehitch.domain.interfaces import ICatalogStore, IHarnessAdapter, ISkillInstaller
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.facade.engine.engine import RehitchEngine
from rehitch.services.catalog import CatalogService
from rehitch.services.transfer import TransferService


class RehitchEngineBuilder:

    """

    Fluent composition builder assembling a `RehitchEngine` with real or custom injected ports.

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
        self._catalog_store: ICatalogStore | None = None
        self._skill_installer: ISkillInstaller | None = None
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
        builder : RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        None.

        """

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
        builder : RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        None.

        """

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
        builder : RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        None.

        """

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
        builder : RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        None.

        """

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
        builder : RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        None.

        """

        self._skill_installer = installer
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
        builder : RehitchEngineBuilder
            Self reference for chained builder calls.


        Raises
        ------
        None.

        """

        self._load_entry_points = enabled
        return self

    def build(self) -> RehitchEngine:

        """

        Resolve configured paths, wire adapters and services, and return a ready `RehitchEngine`.


        Parameters
        ----------
        None.


        Returns
        -------
        engine : RehitchEngine
            Ready-to-run synchronous facade engine.


        Raises
        ------
        None.

        """

        config = self._config or RehitchConfig()
        paths = self._paths if self._paths is not None else resolve_paths()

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
        for custom in self._custom_adapters.values():
            registry.register(custom)
        if self._load_entry_points:
            registry.load_entry_points()

        adapters = registry.as_mapping()
        catalog_store = self._catalog_store or SqliteCatalogStore(paths.rehitch_data_dir / "catalog.db")
        skill_installer = self._skill_installer or RehitchSkillInstaller(paths=paths)
        archive_dir = paths.rehitch_data_dir / "archives"

        catalog_service = CatalogService(catalog_store, tuple(adapters.values()))
        transfer_service = TransferService(
            adapters=adapters,
            config=config,
            journal_factory=lambda: FileTransactionJournal(archive_dir),
        )
        store_paths: dict[HarnessId, str] = {
            "claude": str(paths.claude_home),
            "codex": str(paths.codex_home),
            "antigravity": str(paths.antigravity_cli_home),
            "opencode": str(paths.opencode_db_path),
        }
        return RehitchEngine(
            config=config,
            adapters=adapters,
            store_paths=store_paths,
            catalog_store=catalog_store,
            catalog_service=catalog_service,
            transfer_service=transfer_service,
            skill_installer=skill_installer,
        )
