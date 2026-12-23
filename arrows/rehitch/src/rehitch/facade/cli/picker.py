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


def prompt_import_workspace(
    source_cwd: str | None,
    source_os: str,
    git_remote: str | None,
    git_branch: str | None,
    current_cwd: str,
) -> tuple[str, bool] | None:

    """

    Prompt interactively for a local workspace directory when an imported bundle's own path is not usable here.


    Parameters
    ----------
    source_cwd : str | None
        Original workspace path recorded on the exporting machine.
    source_os : str
        Source OS family recorded in the bundle manifest.
    git_remote : str | None
        Sanitized git origin URL hint, if available.
    git_branch : str | None
        Git branch hint, if available.
    current_cwd : str
        Caller's current working directory on this machine.


    Returns
    -------
    choice : tuple[str, bool] | None
        Selected local directory and `create_cwd` flag, or `None` when canceled.


    Raises
    ------
    None.

    """

    hint_parts = [f"Source workspace '{source_cwd or '(unset)'}' ({source_os}) cannot be used on this machine as recorded."]
    if git_remote:
        branch_note = f" [{git_branch}]" if git_branch else ""
        hint_parts.append(f"Repo: {git_remote}{branch_note}")
    action = questionary.select(
        " ".join(hint_parts) + " Where should this session be bound?",
        choices=[
            questionary.Choice(title=f"Use current directory ({current_cwd})", value="current"),
            questionary.Choice(title="Enter an existing local directory path", value="existing"),
            questionary.Choice(title="Create and bind a new local directory", value="create"),
            questionary.Choice(title="Cancel import", value="cancel"),
        ],
    ).ask()
    if action == "current":
        return current_cwd, False
    if action in {"existing", "create"}:
        entered = questionary.path(
            "Local workspace directory path:",
            default=current_cwd,
            only_directories=True,
        ).ask()
        if isinstance(entered, str) and entered.strip():
            return entered.strip(), action == "create"
    return None
