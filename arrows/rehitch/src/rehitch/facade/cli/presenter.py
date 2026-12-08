import json
from collections.abc import Mapping, Sequence

from pydantic import BaseModel

from rehitch.facade.schemas import (
    ProviderStatusReport,
    SessionInspectReport,
    SessionSummaryReport,
    SkillInitReport,
    TransferReport,
)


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
    return json.dumps(data, ensure_ascii=False, indent=2)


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
        for r in reports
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
        for r in reports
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
    return "\n".join(lines)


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
    lines.append(f"Resume:  {report.resume_command}")
    return "\n".join(lines)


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

    return "\n".join(f"{a.harness:12s} {a.status:18s} {a.path}" for a in report.actions)
