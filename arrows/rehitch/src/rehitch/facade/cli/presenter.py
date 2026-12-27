import json
from collections.abc import Mapping, Sequence

from pydantic import BaseModel

from rehitch.facade.cli.plain_text import plain_json, plain_line
from rehitch.facade.schemas import (
    BundleInspectReport,
    CleanReport,
    EarlierCopyReport,
    ExportReport,
    ImportReport,
    ProviderStatusReport,
    SessionInspectReport,
    SessionSummaryReport,
    SkillInitReport,
    StoredFileReport,
    TransferCountsReport,
    TransferReport,
)


_EXPORT_LABELS = {"atif": "Exported trajectory", "markdown": "Exported transcript"}
# Tokens above which a transcript is longer than what many chats take in at once.
_LONG_FOR_A_CHAT = 100_000


def _with_plain_text(value: object) -> object:
    if isinstance(value, str):
        return plain_line(value)
    if isinstance(value, dict):
        return {key: _with_plain_text(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_with_plain_text(item) for item in value]
    return value


def _printable[ReportT: BaseModel](report: ReportT) -> ReportT:
    return type(report).model_validate(_with_plain_text(report.model_dump()))


def _one_line(text: str | None, fallback: str) -> str:
    cleaned = " ".join((text or "").split())
    return cleaned if cleaned else fallback


def to_json(payload: BaseModel | Sequence[BaseModel] | Mapping[str, object]) -> str:

    """

    Serialize a Pydantic facade model, sequence of models, or mapping cleanly to indented JSON.


    Parameters
    ----------
    payload : BaseModel | Sequence[BaseModel] | Mapping[str, object]
        Report structure produced by the facade engine.


    Returns
    -------
    text : str
        Deterministic UTF-8 JSON representation.


    Raises
    ------
    None.

    """

    if isinstance(payload, BaseModel):
        data: object = payload.model_dump(mode="json")
    elif isinstance(payload, Mapping):
        data = dict(payload)
    else:
        data = [item.model_dump(mode="json") for item in payload]
    return plain_json(json.dumps(data, ensure_ascii=False, indent=2))


def format_providers(reports: Sequence[ProviderStatusReport]) -> str:

    """

    Render provider installation and store status rows for terminal display.


    Parameters
    ----------
    reports : Sequence[ProviderStatusReport]
        Ordered provider status models.


    Returns
    -------
    rendered : str
        Human-readable provider summary lines.


    Raises
    ------
    None.

    """

    lines = [
        f"{r.harness:12s} {'OK' if r.installed else '--':2s}  {r.detail:24s}  {r.store_path}"
        for r in map(_printable, reports)
    ]
    return "\n".join(lines)


def format_sessions(reports: Sequence[SessionSummaryReport]) -> str:

    """

    Render session listing rows with harness, ID, title, model, and workspace path.


    Parameters
    ----------
    reports : Sequence[SessionSummaryReport]
        Session summaries returned by `list_sessions` or `search_catalog`.


    Returns
    -------
    rendered : str
        Formatted terminal listing lines.


    Raises
    ------
    None.

    """

    if not reports:
        return "No matching sessions found."
    lines = [
        f"[{r.harness:11s}] {r.session_id[:16]}  {(r.updated_at or ''):24s}  "
        f"{(r.primary_model or '-'):20s}  {_one_line(r.title, '(untitled)')}  ({r.cwd or 'no cwd'})"
        for r in map(_printable, reports)
    ]
    return "\n".join(lines)


def format_inspect(report: SessionInspectReport) -> str:

    """

    Render structural counts, model history, and boundary status for `rehitch inspect`.


    Parameters
    ----------
    report : SessionInspectReport
        Inspection report computed for one session.


    Returns
    -------
    rendered : str
        Multi-line structural breakdown.


    Raises
    ------
    None.

    """

    report = _printable(report)
    lines = [
        f"Session:   {report.session_id} ({report.harness})",
        f"Title:     {_one_line(report.title, '(untitled)')}",
        f"Workspace: {report.cwd or 'unset'}",
        f"Models:    {', '.join(report.models_used) or 'unknown'}",
        f"Turns:     user={report.user_turns}, assistant={report.assistant_turns}, tools={report.tool_exchanges}",
        (
            "Provenance: "
            f"reasoning={report.reasoning_summaries}, switches={report.state_switches}, "
            f"subagents={report.subagent_runs}, artifacts={report.artifacts}, "
            f"memories={report.memories}, compactions={report.compactions}, hops={report.origin_hops}"
        ),
        f"Tokens:    ~{report.estimated_tokens} (needs_trim={report.needs_boundary_trim})",
    ]
    if report.preview_events:
        lines.append("Preview:")
        lines.extend(f"  - {line}" for line in report.preview_events)
    if report.turns:
        lines.append("Turn  Tools  Prompt")
        lines.extend(f"{turn.number:4d}  {turn.tool_exchanges:5d}  {turn.prompt}" for turn in report.turns)
    return "\n".join(lines)


def _file_lines(counts: TransferCountsReport) -> list[str]:
    if not (counts.files_attached or counts.files_as_text or counts.files_left_out):
        return []
    return [f"Files:   {counts.files_attached} attached, {counts.files_as_text} as text, {counts.files_left_out} left out with a note"]


def _earlier_copy_lines(copy: EarlierCopyReport | None) -> list[str]:
    if copy is None:
        return []
    if copy.state == "none":
        return ["Earlier: no earlier copy of this session was found"]
    name = f"Earlier: {(copy.session_id or '')[:12]}"
    if copy.state == "planned":
        return [f"{name} would be backed up and removed"]
    lines = [f"{name} removed" if copy.state == "replaced" else f"{name} {copy.note}, so it stays beside the new one"]
    if copy.backup_path:
        lines.append(f"Backup:  {copy.backup_path}")
    return lines


def format_transfer(report: TransferReport) -> str:

    """

    Render completed or dry-run transfer verification stats and exact resume command.


    Parameters
    ----------
    report : TransferReport
        Public transfer result returned by `RehitchEngine.transfer`.


    Returns
    -------
    rendered : str
        Terminal summary ending cleanly with the native resume command.


    Raises
    ------
    None.

    """

    report = _printable(report)
    mode = "Dry run verified" if report.dry_run else "Verified transfer"
    c = report.counts
    lines = [
        f"{mode}: {report.source_harness} ({report.source_session_id[:12]}) -> {report.target_harness} ({report.target_session_id[:12]})",
        f"Counts: user={c.user_messages}, assistant={c.assistant_messages}, tools={c.tool_exchanges}, "
        f"reasoning={c.reasoning_summaries_inlined}, switches={c.state_switches_preserved}, "
        f"subagents={c.subagent_runs_inlined}, artifacts={c.artifacts_materialized}, "
        f"memories={c.memories_carried}, compactions={c.compactions_emitted}, "
        f"trimmed={c.interrupted_events_trimmed}, stripped_sigs={c.opaque_signatures_stripped}",
    ]
    if report.archive_path:
        lines.append(f"Archive: {report.archive_path}")
    lines.extend(_file_lines(c))
    lines.extend(_earlier_copy_lines(report.earlier_copy))
    lines.append(f"Resume:  {report.resume_command}")
    return "\n".join(lines)


def _readable_size(byte_size: int) -> str:
    return f"{byte_size / 1_048_576:.1f} MB" if byte_size >= 1_048_576 else f"{byte_size / 1_024:.1f} KB"


def _count_files(files: Sequence[StoredFileReport]) -> str:
    return "1 file" if len(files) == 1 else f"{len(files)} files"


def _total_size(files: Sequence[StoredFileReport]) -> str:
    return _readable_size(sum(file.byte_size for file in files))


def format_clean(report: CleanReport) -> str:

    """

    Render what a cleanup deletes, or would delete, and what it keeps.


    Parameters
    ----------
    report : CleanReport
        Public report returned by `RehitchEngine.clean`.


    Returns
    -------
    rendered : str
        One line per file that goes, and the totals.


    Raises
    ------
    None.

    """

    report = _printable(report)
    lines = [
        f"{file.kind:8s} {file.made_at[:10]}  {_readable_size(file.byte_size):>10s}  {file.path}"
        for file in report.removable
    ]
    if report.removable:
        verb = "Deleted" if report.deleted else "Would delete"
        lines.append(f"{verb} {_count_files(report.removable)}, {_total_size(report.removable)}.")
        if not report.deleted:
            lines.append("Run `rehitch clean --yes` to delete them.")
    else:
        lines.append("Nothing to delete.")
    if report.kept:
        lines.append(f"Kept {_count_files(report.kept)}, recent or in use, {_total_size(report.kept)}.")
    return "\n".join([*lines, *report.notes])


def format_skill_init(report: SkillInitReport) -> str:

    """

    Render per-harness `/rehitch` skill installation or removal actions.


    Parameters
    ----------
    report : SkillInitReport
        Result produced by `RehitchEngine.init_skills`.


    Returns
    -------
    rendered : str
        One formatted status line per target harness.


    Raises
    ------
    None.

    """

    return "\n".join(f"{a.harness:12s} {a.status:18s} {a.path}" for a in _printable(report).actions)


def format_bundle_inspect(report: BundleInspectReport) -> str:

    """

    Render verified `.rehitch` archive manifest metadata for terminal inspection.


    Parameters
    ----------
    report : BundleInspectReport
        Public bundle inspection summary.


    Returns
    -------
    rendered : str
        Multi-line manifest summary including source OS, git hints, and payload flags.


    Raises
    ------
    None.

    """

    report = _printable(report)
    lines = [
        f"Bundle:    {report.bundle_path} (v{report.schema_version}, mode={report.mode})",
        f"Source:    {report.source_harness} ({report.source_session_id}) on {report.source_os}",
        f"Title:     {_one_line(report.title, '(untitled)')}",
        f"Workspace: {report.source_cwd or 'unset'}",
        f"Model:     {report.primary_model or 'unknown'}",
        f"Exported:  {report.exported_at} (rehitch {report.rehitch_version})",
        (
            "Contents:  "
            f"entries={report.entry_count}, bytes={report.total_payload_bytes}, "
            f"native={report.includes_native}, memories={report.includes_memories}, "
            f"opaque_sigs={report.includes_opaque_signatures}"
        ),
    ]
    if report.git and (report.git.remote_url or report.git.branch or report.git.repo_name):
        git_parts = [
            p
            for p in (
                report.git.remote_url,
                f"branch={report.git.branch}" if report.git.branch else None,
                f"commit={report.git.head_commit[:12]}" if report.git.head_commit else None,
            )
            if p
        ]
        lines.append(f"Git:       {', '.join(git_parts)}")
    return "\n".join(lines)


def _secret_lines(report: ExportReport) -> list[str]:
    lines: list[str] = []
    if report.secrets_found:
        kinds = ", ".join(f"{count} {label}" for label, count in report.secrets_found.items())
        if report.secrets_redacted:
            lines.append(f"Secrets: {kinds} replaced by labels")
        else:
            verb = "would be" if report.dry_run else "are"
            lines.append(f"WARNING: {kinds} {verb} in this file. Add --redact to replace them.")
    if report.unclear_strings:
        lines.append(f"Note:    {report.unclear_strings} other strings look random and were left as they are")
    return lines


def _transcript_lines(report: ExportReport) -> list[str]:
    c = report.counts
    lines = [f"Length:  about {report.estimated_tokens:,} tokens"]
    if report.estimated_tokens > _LONG_FOR_A_CHAT:
        lines.append("Note:    many chats read less than that. `--short` and `--turns` make it smaller.")
    if c.files_as_text or c.files_left_out:
        lines.append(f"Files:   {c.files_as_text} as text, {c.files_left_out} named and not included")
    return lines


def _package_lines(report: ExportReport, counted: str) -> list[str]:
    lines = [
        f"Mode:    {report.mode} (native={report.includes_native}, "
        f"memories={report.includes_memories}, opaque_sigs={report.includes_opaque_signatures})",
        counted,
        f"Archive: entries={report.entry_count}, bytes={report.byte_size}, sha256={report.bundle_sha256[:16]}",
    ]
    if report.git and report.git.remote_url:
        branch_note = f" ({report.git.branch})" if report.git.branch else ""
        lines.append(f"Git:     {report.git.remote_url}{branch_note}")
    if report.counts.files_left_out:
        lines.append(
            f"Files:   {report.counts.files_left_out} named by digest alone. An output name that ends in .atif.tar.zst "
            "takes them along."
        )
    return lines


def format_export(report: ExportReport) -> str:

    """

    Render what an export wrote, or would write.


    Parameters
    ----------
    report : ExportReport
        Public export report returned by `RehitchEngine.export_session`.


    Returns
    -------
    rendered : str
        Terminal summary with the path, the counts, and the size, and with the digest of a bundle or a trajectory.


    Raises
    ------
    None.

    """

    report = _printable(report)
    label = "Dry run export" if report.dry_run else _EXPORT_LABELS.get(report.mode, "Exported bundle")
    c = report.counts
    counted = (
        f"Counts:  user={c.user_messages}, assistant={c.assistant_messages}, "
        f"tools={c.tool_exchanges}, subagents={c.subagent_runs_inlined}, "
        f"artifacts={c.artifacts_materialized}, memories={c.memories_carried}, "
        f"compactions={c.compactions_emitted}, trimmed={c.interrupted_events_trimmed}"
    )
    lines = [f"{label}: {report.source_harness} ({report.source_session_id[:12]}) -> {report.bundle_path}"]
    lines += [counted, *_transcript_lines(report)] if report.mode == "markdown" else _package_lines(report, counted)
    lines.extend(_secret_lines(report))
    return "\n".join(lines)


def format_import(report: ImportReport) -> str:

    """

    Render completed or dry-run portable `.rehitch` import results and resume command.


    Parameters
    ----------
    report : ImportReport
        Public import report returned by `RehitchEngine.import_bundle`.


    Returns
    -------
    rendered : str
        Terminal summary ending with the target harness resume command.


    Raises
    ------
    None.

    """

    report = _printable(report)
    mode_label = "Dry run import" if report.dry_run else "Verified import"
    c = report.counts
    remap_note = " (remapped)" if report.cwd_remapped else ""
    lines = [
        (
            f"{mode_label} ({report.applied_mode}): "
            f"{report.source_harness} ({report.source_session_id[:12]}) -> "
            f"{report.target_harness} ({report.target_session_id[:12]})"
        ),
        f"Workspace: {report.effective_cwd or 'unset'}{remap_note}",
        (
            f"Counts:    user={c.user_messages}, assistant={c.assistant_messages}, "
            f"tools={c.tool_exchanges}, subagents={c.subagent_runs_inlined}, "
            f"artifacts={c.artifacts_materialized}, memories={c.memories_carried}, "
            f"compactions={c.compactions_emitted}"
        ),
    ]
    if report.archive_path:
        lines.append(f"Archive:   {report.archive_path}")
    lines.extend(_file_lines(c))
    lines.append(f"Resume:    {report.resume_command}")
    return "\n".join(lines)
