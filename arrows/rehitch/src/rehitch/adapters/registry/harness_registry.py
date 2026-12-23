from collections.abc import Callable

from rehitch.core.logging import get_package_logger
from rehitch.core.plugins import discover_adapter_entry_points
from rehitch.domain.exceptions import SessionNotFoundError
from rehitch.domain.interfaces import IHarnessAdapter
from rehitch.domain.schemas.provenance import HARNESS_IDS, HarnessId

logger = get_package_logger("adapters.registry")


class HarnessRegistry:

    """

    Registry holding built-in and entry-point harness adapters keyed by canonical identifier.


    Usage
    -----
    Register built-in adapters explicitly or discover third-party entry points
    with per-plugin fault isolation.
    ```python
    from rehitch.adapters.harnesses.claude import ClaudeAdapter
    from rehitch.adapters.registry import HarnessRegistry

    registry = HarnessRegistry()
    registry.register(ClaudeAdapter())
    adapter = registry.get("claude")
    ```

    """

    def __init__(self) -> None:

        """

        Initialize an empty ordered adapter registry.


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

        self._adapters: dict[HarnessId, IHarnessAdapter] = {}

    def register(self, adapter: IHarnessAdapter) -> None:

        """

        Register a harness adapter instance under its declared `harness_id`.


        Parameters
        ----------
        adapter : IHarnessAdapter
            Adapter satisfying the domain `IHarnessAdapter` protocol.


        Returns
        -------
        None.


        Raises
        ------
        TypeError
            If `adapter` does not implement `IHarnessAdapter`.
        ValueError
            If `adapter` declares a `harness_id` outside the four supported harnesses.

        """

        if not isinstance(adapter, IHarnessAdapter):
            raise TypeError(f"adapter must implement IHarnessAdapter. Received: {adapter} with type {type(adapter)}")
        harness = adapter.harness_id()
        if harness not in HARNESS_IDS:
            raise ValueError(f"adapter must serve one of {', '.join(HARNESS_IDS)}. Received: {harness!r}")
        self._adapters[harness] = adapter

    def get(self, harness_id: HarnessId) -> IHarnessAdapter:

        """

        Return the registered adapter for `harness_id`.


        Parameters
        ----------
        harness_id : HarnessId
            Canonical identifier of the requested harness.


        Returns
        -------
        IHarnessAdapter
            Registered adapter implementation.


        Raises
        ------
        SessionNotFoundError
            When `harness_id` has no registered adapter.

        """

        adapter = self._adapters.get(harness_id)
        if adapter is None:
            raise SessionNotFoundError(f"No harness adapter registered for '{harness_id}'.")
        return adapter

    def as_mapping(self) -> dict[HarnessId, IHarnessAdapter]:

        """

        Return a shallow mapping copy suitable for injecting into `TransferService`.


        Parameters
        ----------
        None.


        Returns
        -------
        mapping : dict[HarnessId, IHarnessAdapter]
            Dictionary mapping canonical harness IDs to registered adapter objects.


        Raises
        ------
        None.

        """

        return dict(self._adapters)

    def all_adapters(self) -> tuple[IHarnessAdapter, ...]:

        """

        Return all registered harness adapters in registration order.


        Parameters
        ----------
        None.


        Returns
        -------
        adapters : tuple[IHarnessAdapter, ...]
            Tuple of registered harness adapter instances.


        Raises
        ------
        None.

        """

        return tuple(self._adapters.values())

    def find_by_path(self, path: str) -> IHarnessAdapter | None:

        """

        Locate the first registered adapter claiming ownership of filesystem `path`.


        Parameters
        ----------
        path : str
            Filesystem path tested via each adapter's `owns_path`.


        Returns
        -------
        IHarnessAdapter | None
            Owning adapter, or `None` when no registered adapter claims the path.


        Raises
        ------
        None.

        """

        for adapter in self._adapters.values():
            if adapter.owns_path(path):
                return adapter
        return None

    def register_plugin_candidates(self, candidates: tuple[tuple[str, object], ...]) -> int:

        """

        Construct and register candidate plugin adapters while logging and skipping broken entries.


        Parameters
        ----------
        candidates : tuple[tuple[str, object], ...]
            Pairs of entry-point name and loaded adapter object or zero-argument factory.


        Returns
        -------
        loaded_count : int
            Count of valid plugin adapters registered.


        Raises
        ------
        None.

        """

        count = 0
        for name, plugin_obj in candidates:
            try:
                candidate: object = (
                    plugin_obj()
                    if callable(plugin_obj) and not isinstance(plugin_obj, IHarnessAdapter)
                    else plugin_obj
                )
            except Exception:
                logger.exception("Skipping plugin '%s': failed to construct adapter", name)
                continue
            if not isinstance(candidate, IHarnessAdapter):
                logger.warning("Skipping plugin '%s': object does not implement IHarnessAdapter", name)
                continue
            try:
                self.register(candidate)
            except Exception as exc:
                logger.warning("Skipping plugin '%s': failed to register adapter: %s", name, exc)
                continue
            count += 1
        return count

    def load_entry_points(self, group: str = "rehitch.harnesses") -> int:

        """

        Discover external plugin harness adapters from installed Python entry points.


        Parameters
        ----------
        group : str
            Entry-point group name consulted for plugin registration.


        Returns
        -------
        loaded_count : int
            Count of valid plugin adapters registered from the entry-point group.


        Raises
        ------
        None.

        """

        return self.register_plugin_candidates(discover_adapter_entry_points(group=group))


AdapterFactory = Callable[[], IHarnessAdapter]
