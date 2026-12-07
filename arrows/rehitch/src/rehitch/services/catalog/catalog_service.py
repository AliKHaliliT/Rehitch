from collections.abc import Sequence

from rehitch.domain.interfaces import ICatalogStore, IHarnessAdapter
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import SessionDescriptor


class CatalogService:

    """

    Application service refreshing and querying lightweight cross-harness session catalogs.


    Usage
    -----
    Compose with any `ICatalogStore` and registered `IHarnessAdapter` sequence
    to refresh metadata incrementally and run multi-token searches.
    ```python
    from rehitch.services.catalog import CatalogService

    service = CatalogService(store=catalog_store, adapters=adapters)
    counts = service.refresh()
    ```

    """

    def __init__(self, store: ICatalogStore, adapters: Sequence[IHarnessAdapter]) -> None:

        """

        Bind the catalog persistence store and registered harness adapters.


        Parameters
        ----------
        store : ICatalogStore
            Catalog persistence port used for metadata upserts and queries.
        adapters : Sequence[IHarnessAdapter]
            Registered harness adapters supplying discoverable local sessions.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._store = store
        self._adapters = tuple(adapters)

    def refresh(self, cwd_filter: str | None = None) -> dict[HarnessId, int]:

        """

        Refresh cached descriptors from all registered adapters without reading message bodies.


        Parameters
        ----------
        cwd_filter : str | None
            Optional working-directory filter passed to each adapter's discovery scan.


        Returns
        -------
        counts : dict[HarnessId, int]
            Number of descriptors upserted per harness identifier.


        Raises
        ------
        None.

        """

        counts: dict[HarnessId, int] = {}
        for adapter in self._adapters:
            descriptors = adapter.list_sessions(cwd_filter=cwd_filter)
            counts[adapter.harness_id()] = self._store.upsert_descriptors(descriptors)
        return counts

    def search(
        self,
        query: str | None = None,
        harness: HarnessId | None = None,
        cwd: str | None = None,
        include_paths: bool = False,
        limit: int = 25,
    ) -> list[SessionDescriptor]:

        """

        Query cached session metadata using optional multi-token, harness, and path filters.


        Parameters
        ----------
        query : str | None
            Whitespace-tokenized search query matching title and session ID tokens.
        harness : HarnessId | None
            Optional source harness restriction.
        cwd : str | None
            Optional working-directory filter.
        include_paths : bool
            Whether `query` tokens also search `cwd` and `source_path` fields.
        limit : int
            Maximum number of matching session descriptors returned.


        Returns
        -------
        matches : list[SessionDescriptor]
            Sorted session metadata entries satisfying every active filter.


        Raises
        ------
        None.

        """

        return self._store.search(
            query=query,
            harness=harness,
            cwd=cwd,
            include_paths=include_paths,
            limit=limit,
        )
