from collections.abc import Sequence
from typing import Protocol, runtime_checkable

from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import SessionDescriptor


@runtime_checkable
class ICatalogStore(Protocol):

    """

    Port managing the local metadata catalog for fast discovery and search.

    """

    def upsert_descriptors(self, descriptors: Sequence[SessionDescriptor]) -> int: ...

    def search(
        self,
        query: str | None,
        harness: HarnessId | None,
        cwd: str | None,
        include_paths: bool,
        limit: int,
    ) -> list[SessionDescriptor]: ...
