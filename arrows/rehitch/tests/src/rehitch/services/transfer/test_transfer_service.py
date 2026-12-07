import json
from pathlib import Path

import pytest

from rehitch.adapters.filesystem import FileTransactionJournal
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import (
    AmbiguousSessionError,
    SessionNotFoundError,
    TargetConflictError,
    VerificationFailedError,
)
from rehitch.domain.interfaces import IHarnessAdapter, ITransactionJournal
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    ReasoningSummaryEvent,
    TimelineEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp, ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget
from rehitch.services.formatting import (
    extract_embedded_rehitch_items,
    format_origin_block,
    format_rehitch_event,
)
from rehitch.services.transfer import TransferService


class _MemoryDiskAdapter(IHarnessAdapter):
    def __init__(
        self,
        harness: HarnessId,
        root: Path,
        corrupt_on_write: bool = False,
        existing_target: Path | None = None,
    ) -> None:
        self._harness: HarnessId = harness
        self._root = root
        self._root.mkdir(parents=True, exist_ok=True)
        self._corrupt_on_write = corrupt_on_write
        self._existing_target = existing_target

    def harness_id(self) -> HarnessId:
        return self._harness

    def detect_installation(self) -> tuple[bool, str]:
        return True, "1.0.0"

    def default_token_budget(self) -> int:
        return 160_000

    def list_sessions(self, cwd_filter: str | None = None) -> list[SessionDescriptor]:
        items: list[SessionDescriptor] = []
        for path in sorted(self._root.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            if cwd_filter and data.get("cwd") != cwd_filter:
                continue
            items.append(
                SessionDescriptor(
                    session_id=str(data["session_id"]),
                    harness=self._harness,
                    source_path=str(path),
                    cwd=data.get("cwd"),
                    updated_at=data.get("updated_at"),
                )
            )
        return items

    def owns_path(self, path: str) -> bool:
        return Path(path).parent == self._root

    def read_session(self, path_or_id: str) -> CanonicalSession:
        raw = Path(path_or_id).read_text(encoding="utf-8")
        data = json.loads(raw)
        return CanonicalSession.model_validate(data)

    def write_session(
        self,
        session: CanonicalSession,
        origin: OriginStamp,
        options: TransferOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget:
        target_id = f"written-{session.session_id}"
        target_path = self._root / f"{target_id}.json"
        if self._existing_target is not None:
            journal.replace_bytes_with_backup(str(self._existing_target), b'{"updated":true}')
        rendered_events: list[TimelineEvent] = []
        first_user_seen = False
        for ev in session.events:
            if isinstance(ev, UserMessageEvent) and not first_user_seen:
                first_user_seen = True
                prefix = format_origin_block(origin, self._harness)
                text = f"{prefix}\n\n{ev.text}"
                if self._corrupt_on_write:
                    text = "DROPPED"
                rendered_events.append(ev.model_copy(update={"text": text}))
            elif isinstance(ev, ReasoningSummaryEvent):
                if ev.summary_text:
                    rendered_events.append(ev)
            else:
                rendered_events.append(ev)

        reconstructed_events: list[TimelineEvent] = []
        collected_origins: list[OriginStamp] = list(session.origin_chain)
        for ev in rendered_events:
            if isinstance(ev, UserMessageEvent):
                origins, extra, clean = extract_embedded_rehitch_items(ev.text)
                if origins:
                    collected_origins = list(origins)
                _ = format_rehitch_event
                reconstructed_events.append(ev.model_copy(update={"text": clean}))
            else:
                reconstructed_events.append(ev)

        payload = session.model_copy(
            update={
                "session_id": target_id,
                "source_harness": self._harness,
                "source_path": str(target_path),
                "origin_chain": tuple(collected_origins),
                "events": tuple(reconstructed_events if not self._corrupt_on_write else [
                    ev for ev in rendered_events if not isinstance(ev, AssistantMessageEvent)
                ]),
            }
        )
        journal.write_bytes_exclusive(str(target_path), payload.model_dump_json().encode("utf-8"))
        return WrittenTarget(
            target_harness=self._harness,
            target_session_id=target_id,
            primary_path=str(target_path),
            resume_command=self.resume_command(target_id, origin.cwd),
        )

    def resume_command(self, target_session_id: str, cwd: str | None) -> str:
        return f"{self._harness} --resume {target_session_id}"


def _seed_source(src_dir: Path, session_id: str = "abcdef123456") -> Path:
    ref = ProvenanceRef(source_harness="claude", source_session_id=session_id, record_index=0)
    session = CanonicalSession(
        session_id=session_id,
        source_harness="claude",
        source_path=str(src_dir / f"{session_id}.json"),
        source_sha256="c" * 64,
        cwd="/workspace/repo",
        updated_at="2026-12-07T00:00:00Z",
        events=(
            UserMessageEvent(text="Hello", turn_index=0, provenance=ref),
            ReasoningSummaryEvent(summary_text="Checked files", turn_index=0, provenance=ref),
            AssistantMessageEvent(text="All good.", turn_index=0, provenance=ref),
        ),
        raw_record_count=3,
    )
    path = src_dir / f"{session_id}.json"
    path.write_text(session.model_dump_json(), encoding="utf-8")
    return path


def test_successful_transfer_and_dry_run(tmp_path: Path) -> None:
    src_dir = tmp_path / "claude"
    dst_dir = tmp_path / "codex"
    archives = tmp_path / "archives"
    src_dir.mkdir()
    _seed_source(src_dir)

    adapters: dict[HarnessId, IHarnessAdapter] = {
        "claude": _MemoryDiskAdapter("claude", src_dir),
        "codex": _MemoryDiskAdapter("codex", dst_dir),
    }
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    dry = service.transfer(
        source_spec="abcdef",
        source_harness=None,
        options=TransferOptions(target_harness="codex", dry_run=True),
    )
    assert dry.dry_run is True
    assert list(dst_dir.glob("*.json")) == []

    outcome = service.transfer(
        source_spec="abcdef",
        source_harness=None,
        options=TransferOptions(target_harness="codex"),
    )
    assert outcome.verification.verified is True
    assert outcome.target_harness == "codex"
    assert Path(outcome.target_path).exists()


def test_failed_verification_rolls_back_all_target_writes(tmp_path: Path) -> None:
    src_dir = tmp_path / "claude"
    dst_dir = tmp_path / "codex"
    archives = tmp_path / "archives"
    src_dir.mkdir()
    dst_dir.mkdir()
    _seed_source(src_dir, session_id="abcdef123456")

    existing_sidecar = dst_dir / "MEMORY.md"
    original_bytes = b"# Existing user notes\n"
    existing_sidecar.write_bytes(original_bytes)

    adapters: dict[HarnessId, IHarnessAdapter] = {
        "claude": _MemoryDiskAdapter("claude", src_dir),
        "codex": _MemoryDiskAdapter(
            "codex",
            dst_dir,
            corrupt_on_write=True,
            existing_target=existing_sidecar,
        ),
    }
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    with pytest.raises(VerificationFailedError) as exc_info:
        service.transfer(
            source_spec="abcdef123456",
            source_harness="claude",
            options=TransferOptions(target_harness="codex"),
        )
    assert exc_info.value.exit_code == 4
    assert existing_sidecar.read_bytes() == original_bytes
    assert list(dst_dir.glob("written-*.json")) == []
    assert list(dst_dir.glob("*.rehitch-bak-*")) == []


def test_lookup_errors_and_target_conflict(tmp_path: Path) -> None:
    src_dir = tmp_path / "claude"
    dst_dir = tmp_path / "codex"
    archives = tmp_path / "archives"
    src_dir.mkdir()
    _seed_source(src_dir, "shared111111")
    _seed_source(src_dir, "shared222222")

    adapters: dict[HarnessId, IHarnessAdapter] = {
        "claude": _MemoryDiskAdapter("claude", src_dir),
        "codex": _MemoryDiskAdapter("codex", dst_dir),
    }
    service = TransferService(
        adapters=adapters,
        config=RehitchConfig(),
        journal_factory=lambda: FileTransactionJournal(archives),
    )

    with pytest.raises(AmbiguousSessionError) as amb:
        service.resolve_source("shared")
    assert amb.value.candidates == ("claude:shared111111", "claude:shared222222")

    with pytest.raises(SessionNotFoundError):
        service.resolve_source("missing-session")

    service.transfer("shared111111", "claude", TransferOptions(target_harness="codex"))
    with pytest.raises(TargetConflictError) as conflict:
        service.transfer("shared111111", "claude", TransferOptions(target_harness="codex"))
    assert conflict.value.exit_code == 3
