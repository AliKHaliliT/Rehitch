from collections.abc import Sequence

import questionary

from rehitch.adapters.filesystem import paths_match
from rehitch.domain.schemas.provenance import HARNESS_IDS, HarnessId
from rehitch.facade.schemas import SessionSummaryReport


def _clean_single_line(value: str) -> str:
    return " ".join(value.split())


def _format_choice_label(session: SessionSummaryReport, current_cwd: str | None) -> str:
    title = _clean_single_line(session.title) if session.title else session.session_id[:12]
    cwd_mark = " *" if current_cwd and paths_match(session.cwd, current_cwd) else ""
    model = f" · {session.primary_model}" if session.primary_model else ""
    when = session.updated_at or ""
    return f"[{session.harness}] {title}{model}{cwd_mark} ({when})"


def select_transfer_interactively(
    sessions: Sequence[SessionSummaryReport],
    current_cwd: str | None,
) -> tuple[SessionSummaryReport, HarnessId] | None:

    """

    Launch an interactive cross-platform selector choosing source session and target harness.


    Parameters
    ----------
    sessions : Sequence[SessionSummaryReport]
        Candidate non-subagent sessions ordered with workspace matches first.
    current_cwd : str | None
        Active working directory highlighted with `*` in labels.


    Returns
    -------
    selection : tuple[SessionSummaryReport, HarnessId] | None
        Chosen source summary and destination harness, or `None` when canceled by the user.


    Raises
    ------
    None.

    """

    ordered = sorted(
        sessions,
        key=lambda s: (0 if current_cwd and paths_match(s.cwd, current_cwd) else 1),
    )
    choices = [
        questionary.Choice(title=_format_choice_label(item, current_cwd), value=item)
        for item in ordered
    ]
    chosen = questionary.select("Select a session to rehitch:", choices=choices).ask()
    if not isinstance(chosen, SessionSummaryReport):
        return None

    target = questionary.select(
        "Select target harness:",
        choices=[questionary.Choice(title=hid, value=hid) for hid in HARNESS_IDS],
    ).ask()
    if target not in HARNESS_IDS:
        return None
    return chosen, target
