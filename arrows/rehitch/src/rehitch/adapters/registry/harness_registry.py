from collections.abc import Callable

from rehitch.core.plugins import discover_adapter_entry_points
from rehitch.domain.exceptions import SessionNotFoundError
from rehitch.domain.interfaces import IHarnessAdapter
from rehitch.domain.schemas.provenance import HarnessId


class HarnessRegistry:

    """

    Registry holding built-in and entry-point harness adapters keyed by canonical identifier.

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
        None.

        """

        self._adapters[adapter.harness_id()] = adapter

    def get(self, harness_id: HarnessId) -> IHarnessAdapter:

        """

        Return the registered adapter for `harness_id`.


        Parameters
        ----------
        harness_id : HarnessId
            Canonical identifier of the requested harness.


        Returns
        -------
        adapter : IHarnessAdapter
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
        adapter : IHarnessAdapter | None
            Owning adapter, or `None` when no registered adapter claims the path.


        Raises
        ------
        None.

        """

        for adapter in self._adapters.values():
            if adapter.owns_path(path):
                return adapter
        return None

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

        count = 0
        for _, plugin_obj in discover_adapter_entry_points(group=group):
            candidate: object = plugin_obj() if isinstance(plugin_obj, type) or callable(plugin_obj) else plugin_obj
            if isinstance(candidate, IHarnessAdapter):
                self.register(candidate)
                count += 1
        return count


AdapterFactory = Callable[[], IHarnessAdapter]
