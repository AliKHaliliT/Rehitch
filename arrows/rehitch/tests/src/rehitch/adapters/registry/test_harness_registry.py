import pytest

from rehitch.adapters.registry import HarnessRegistry
from rehitch.domain.exceptions import SessionNotFoundError
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget


class _DummyAdapter(IHarnessAdapter):
    def __init__(self, harness: HarnessId, prefix: str) -> None:
        self._harness: HarnessId = harness
        self._prefix = prefix

    def harness_id(self) -> HarnessId:
        return self._harness

    def detect_installation(self) -> tuple[bool, str]:
        return True, "1.0"

    def default_token_budget(self) -> int:
        return 100_000

    def list_sessions(self, cwd_filter: str | None = None) -> list[SessionDescriptor]:
        return []

    def owns_path(self, path: str) -> bool:
        return path.startswith(self._prefix)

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
        return ""


def test_harness_registry_lookup_and_plugin_group() -> None:
    registry = HarnessRegistry()
    claude = _DummyAdapter("claude", "/claude/")
    registry.register(claude)

    assert registry.get("claude") is claude
    assert registry.find_by_path("/claude/x.jsonl") is claude
    assert registry.find_by_path("/other/x.jsonl") is None
    assert len(registry.all_adapters()) == 1
    assert registry.as_mapping() == {"claude": claude}
    assert registry.load_entry_points("rehitch.nonexistent") == 0

    with pytest.raises(SessionNotFoundError):
        registry.get("codex")
