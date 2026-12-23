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


def test_broken_plugin_candidate_is_logged_and_skipped_without_failing(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from rehitch.core.plugins import discover_adapter_entry_points

    def _exploding_factory() -> object:
        raise RuntimeError("broken plugin init")

    registry = HarnessRegistry()
    codex = _DummyAdapter("codex", "/codex/")
    with caplog.at_level("WARNING", logger="rehitch.adapters.registry"):
        loaded = registry.register_plugin_candidates(
            (
                ("bad_factory", _exploding_factory),
                ("wrong_type", object()),
                ("good_plugin", lambda: codex),
            )
        )

    assert loaded == 1
    assert registry.get("codex") is codex
    assert "bad_factory" in caplog.text
    assert "wrong_type" in caplog.text

    with pytest.raises(TypeError):
        registry.register("not-an-adapter")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        discover_adapter_entry_points("   ")



class _UnreadableIdAdapter(_DummyAdapter):
    def harness_id(self) -> HarnessId:
        raise RuntimeError("id lookup exploded")


def test_unknown_harness_id_is_refused_and_a_plugin_carrying_one_never_breaks_the_rest(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # A fifth id used to register, and the first listing then failed for every harness.
    fifth = _DummyAdapter("my_harness", "/my/")  # type: ignore[arg-type]
    codex = _DummyAdapter("codex", "/codex/")
    registry = HarnessRegistry()

    with pytest.raises(ValueError, match="my_harness"):
        registry.register(fifth)

    with caplog.at_level("WARNING", logger="rehitch.adapters.registry"):
        loaded = registry.register_plugin_candidates(
            (
                ("fifth_plugin", lambda: fifth),
                ("unreadable_plugin", _UnreadableIdAdapter("claude", "/claude/")),
                ("codex_plugin", lambda: codex),
            )
        )

    assert loaded == 1
    assert registry.as_mapping() == {"codex": codex}
    assert "fifth_plugin" in caplog.text
    assert "my_harness" in caplog.text
    assert "unreadable_plugin" in caplog.text
