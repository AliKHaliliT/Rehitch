from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.domain.schemas.provenance import HARNESS_IDS
from rehitch.domain.schemas.transfers import (
    TransferOutcome,
    TransformationCounts,
    VerificationReport,
)
from rehitch.facade.translators import outcome_to_transfer_report

_INT_GE0 = st.integers(min_value=0, max_value=10_000)
_TEXT = st.text(min_size=1, max_size=64)


@settings(derandomize=True, database=None, max_examples=100)
@given(
    source_id=_TEXT,
    target_id=_TEXT,
    src_harness=st.sampled_from(HARNESS_IDS),
    dst_harness=st.sampled_from(HARNESS_IDS),
    dry_run=st.booleans(),
    tokens=_INT_GE0,
    counts_vals=st.tuples(*([_INT_GE0] * 14)),
    ver_vals=st.tuples(*([_INT_GE0] * 8)),
    verified=st.booleans(),
    warnings=st.lists(st.text(min_size=1, max_size=40), max_size=4),
    sidecars=st.lists(_TEXT, max_size=3),
    archive=st.one_of(st.none(), _TEXT),
    effective_cwd=st.one_of(st.none(), _TEXT),
)
def test_property_transfer_outcome_crosses_facade_without_loss(
    source_id: str,
    target_id: str,
    src_harness: str,
    dst_harness: str,
    dry_run: bool,
    tokens: int,
    counts_vals: tuple[int, ...],
    ver_vals: tuple[int, ...],
    verified: bool,
    warnings: list[str],
    sidecars: list[str],
    archive: str | None,
    effective_cwd: str | None,
) -> None:
    counts = TransformationCounts(
        user_messages=counts_vals[0],
        assistant_messages=counts_vals[1],
        tool_exchanges=counts_vals[2],
        reasoning_summaries_inlined=counts_vals[3],
        opaque_signatures_stripped=counts_vals[4],
        state_switches_preserved=counts_vals[5],
        subagent_runs_inlined=counts_vals[6],
        artifacts_materialized=counts_vals[7],
        memories_carried=counts_vals[8],
        compactions_emitted=counts_vals[9],
        interrupted_events_trimmed=counts_vals[10],
        files_attached=counts_vals[11],
        files_as_text=counts_vals[12],
        files_left_out=counts_vals[13],
    )
    verification = VerificationReport(
        verified=verified,
        expected_user_turns=ver_vals[0],
        actual_user_turns=ver_vals[1],
        expected_assistant_turns=ver_vals[2],
        actual_assistant_turns=ver_vals[3],
        expected_tool_exchanges=ver_vals[4],
        actual_tool_exchanges=ver_vals[5],
        expected_rehitch_events=ver_vals[6],
        actual_rehitch_events=ver_vals[7],
        warnings=tuple(warnings),
    )
    outcome = TransferOutcome(
        source_session_id=source_id,
        source_harness=src_harness,
        target_harness=dst_harness,
        target_session_id=target_id,
        target_path="/workspace/out/session",
        sidecar_paths=tuple(sidecars),
        archive_path=archive,
        effective_cwd=effective_cwd,
        resume_command=f"{dst_harness} --resume {target_id}",
        dry_run=dry_run,
        estimated_tokens=tokens,
        counts=counts,
        verification=verification,
    )
    report = outcome_to_transfer_report(outcome)

    assert report.source_session_id == outcome.source_session_id
    assert report.source_harness == outcome.source_harness
    assert report.target_harness == outcome.target_harness
    assert report.target_session_id == outcome.target_session_id
    assert report.target_path == outcome.target_path
    assert report.sidecar_paths == outcome.sidecar_paths
    assert report.archive_path == outcome.archive_path
    assert report.effective_cwd == outcome.effective_cwd
    assert report.resume_command == outcome.resume_command
    assert report.dry_run == outcome.dry_run
    assert report.estimated_tokens == outcome.estimated_tokens
    assert report.counts.model_dump() == outcome.counts.model_dump()
    assert report.verification.model_dump() == outcome.verification.model_dump()


@settings(derandomize=True, database=None, max_examples=60)
@given(
    source_id=_TEXT,
    target_id=_TEXT,
    src_harness=st.sampled_from(HARNESS_IDS),
    dst_harness=st.sampled_from(HARNESS_IDS),
    applied_mode=st.sampled_from(("native", "canonical")),
    cwd_remapped=st.booleans(),
    dry_run=st.booleans(),
    tokens=_INT_GE0,
    entry_count=st.integers(min_value=1, max_value=50),
    byte_size=_INT_GE0,
)
def test_property_bundle_outcomes_cross_facade_without_loss(
    source_id: str,
    target_id: str,
    src_harness: str,
    dst_harness: str,
    applied_mode: str,
    cwd_remapped: bool,
    dry_run: bool,
    tokens: int,
    entry_count: int,
    byte_size: int,
) -> None:
    from typing import Literal, cast

    from rehitch.domain.schemas.bundles import ExportOutcome, GitContextHint, ImportOutcome
    from rehitch.domain.schemas.provenance import HarnessId
    from rehitch.facade.translators import export_outcome_to_report, import_outcome_to_report

    src_h = cast("HarnessId", src_harness)
    dst_h = cast("HarnessId", dst_harness)
    mode = cast("Literal['native', 'canonical']", applied_mode)

    counts = TransformationCounts(user_messages=2, assistant_messages=2, tool_exchanges=1)
    verification = VerificationReport(
        verified=True,
        expected_user_turns=2,
        actual_user_turns=2,
        expected_assistant_turns=2,
        actual_assistant_turns=2,
        expected_tool_exchanges=1,
        actual_tool_exchanges=1,
        expected_rehitch_events=0,
        actual_rehitch_events=0,
    )
    git = GitContextHint(remote_url="https://github.com/org/repo.git", branch="main")
    exp_outcome = ExportOutcome(
        bundle_path="/bundles/out.rehitch",
        mode="hybrid",
        source_harness=src_h,
        source_session_id=source_id,
        source_cwd="/work/src",
        git=git,
        includes_native=True,
        includes_memories=True,
        includes_opaque_signatures=False,
        entry_count=entry_count,
        byte_size=byte_size,
        bundle_sha256="a" * 64,
        dry_run=dry_run,
        estimated_tokens=tokens,
        counts=counts,
    )
    exp_report = export_outcome_to_report(exp_outcome)
    assert exp_report.bundle_path == exp_outcome.bundle_path
    assert exp_report.entry_count == exp_outcome.entry_count
    assert exp_report.byte_size == exp_outcome.byte_size
    assert exp_report.git is not None and exp_report.git.remote_url == git.remote_url
    assert exp_report.counts.model_dump() == counts.model_dump()

    imp_outcome = ImportOutcome(
        bundle_path="/bundles/out.rehitch",
        applied_mode=mode,
        source_harness=src_h,
        source_session_id=source_id,
        source_os="nt",
        source_cwd=r"D:\work\src",
        target_harness=dst_h,
        target_session_id=target_id,
        target_path="/work/dst/session",
        effective_cwd="/work/dst",
        cwd_remapped=cwd_remapped,
        git=git,
        resume_command=f"{dst_harness} --resume {target_id}",
        dry_run=dry_run,
        estimated_tokens=tokens,
        counts=counts,
        verification=verification,
    )
    imp_report = import_outcome_to_report(imp_outcome)
    assert imp_report.applied_mode == imp_outcome.applied_mode
    assert imp_report.cwd_remapped == imp_outcome.cwd_remapped
    assert imp_report.source_os == imp_outcome.source_os
    assert imp_report.counts.model_dump() == counts.model_dump()
    assert imp_report.verification.model_dump() == verification.model_dump()
