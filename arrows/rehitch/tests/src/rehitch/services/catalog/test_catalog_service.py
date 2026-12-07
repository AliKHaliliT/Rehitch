from collections.abc import Sequence

from rehitch.domain.interfaces import ICatalogStore, IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget
from rehitch.services.catalog import CatalogService


class _FakeCatalogStore(ICatalogStore):
    def __init__(self) -> None:
        self.items: list[SessionDescriptor] = []

    def upsert_descriptors(self, descriptors: Sequence[SessionDescriptor]) -> int:
        self.items.extend(descriptors)
        return len(descriptors)

    def search(
        self,
        query: str | None,
        harness: HarnessId | None,
        cwd: str | None,
        include_paths: bool,
        limit: int,
    ) -> list[SessionDescriptor]:
        tokens = [tok.lower() for tok in (query or "").split()]
        matched: list[SessionDescriptor] = []
        for item in self.items:
            if harness is not None and item.harness != harness:
                continue
            if cwd is not None and item.cwd != cwd:
                continue
            haystack = f"{item.title or ''} {item.session_id}".lower()
            if include_paths:
                haystack += f" {item.cwd or ''} {item.source_path}".lower()
            if all(tok in haystack for tok in tokens):
                matched.append(item)
        return matched[:limit]


class _FakeListAdapter(IHarnessAdapter):
    def __init__(self, harness: HarnessId, descriptors: list[SessionDescriptor]) -> None:
        self._harness: HarnessId = harness
        self._descriptors = descriptors

    def harness_id(self) -> HarnessId:
        return self._harness

    def detect_installation(self) -> tuple[bool, str]:
        return True, "1.0.0"

    def default_token_budget(self) -> int:
        return 160_000

    def list_sessions(self, cwd_filter: str | None = None) -> list[SessionDescriptor]:
        if cwd_filter is None:
            return list(self._descriptors)
        return [d for d in self._descriptors if d.cwd == cwd_filter]

    def owns_path(self, path: str) -> bool:
        return False

    def read_session(self, path_or_id: str) -> CanonicalSession:
        raise NotImplementedError

    def write_session(
        self,
        session: CanonicalSession,
        origin: OriginStamp,
        options: TransferOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:
        raise NotImplementedError

    def resume_command(self, target_session_id: str, cwd: str | None) -> str:
        return target_session_id


def test_catalog_service_refreshes_and_searches() -> None:
    store = _FakeCatalogStore()
    claude = _FakeListAdapter(
        "claude",
        [
            SessionDescriptor(
                session_id="sess-alpha-1",
                harness="claude",
                source_path="/repo/alpha.jsonl",
                cwd="/repo/app",
                title="Refactor auth service",
            )
        ],
    )
    codex = _FakeListAdapter(
        "codex",
        [
            SessionDescriptor(
                session_id="sess-beta-2",
                harness="codex",
                source_path="/repo/beta.jsonl",
                cwd="/repo/other",
                title="Tune database index",
            )
        ],
    )
    service = CatalogService(store=store, adapters=[claude, codex])
    counts = service.refresh()
    assert counts == {"claude": 1, "codex": 1}

    hits = service.search(query="auth refactor", harness="claude", include_paths=False, limit=10)
    assert [hit.session_id for hit in hits] == ["sess-alpha-1"]
    path_hits = service.search(query="other", include_paths=True, limit=10)
    assert [hit.session_id for hit in path_hits] == ["sess-beta-2"]
