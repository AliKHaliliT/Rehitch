from collections.abc import Sequence
from pathlib import Path

from rehitch.adapters.filesystem import find_in_files, is_file_open, is_named_by_program
from rehitch.domain.interfaces import ICopyKeeper
from rehitch.domain.schemas.provenance import HarnessId


class ClaudeCopyKeeper(ICopyKeeper):

    """

    Looks after the sessions Rehitch put into Claude Code's project folders.

    """

    def __init__(self, claude_home: Path) -> None:

        """

        Bind the store the sessions are in.


        Parameters
        ----------
        claude_home : Path
            Claude Code folder (`~/.claude`).


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._home = claude_home

    def harness_id(self) -> HarnessId:

        """

        Name the harness.


        Parameters
        ----------
        None.


        Returns
        -------
        harness : HarnessId
            Always `claude`.


        Raises
        ------
        None.

        """

        return "claude"

    def holds(self, path: str) -> bool:

        """

        Tell whether a session of this store is where a transfer left it.


        Parameters
        ----------
        path : str
            Path that the transfer reported.


        Returns
        -------
        held : bool
            `False` for a session that is gone, or that is not in this store.


        Raises
        ------
        None.

        """

        file = Path(path)
        return file.is_file() and not file.is_symlink() and file.resolve().parent.parent == (self._home / "projects").resolve()

    def explain_use(self, session_id: str, path: str) -> str | None:

        """

        Say what speaks against removing a session although its text did not change.


        Parameters
        ----------
        session_id : str
            Session that would go.
        path : str
            Path that the transfer reported.


        Returns
        -------
        reason : str | None
            End of a sentence that starts with the session, or `None` when nothing is known.


        Raises
        ------
        None.

        """

        file = Path(path)
        # A running Claude Code keeps one small file for itself that names its session.
        if is_file_open(file) or find_in_files((self._home / "sessions").glob("*.json"), [session_id]):
            return "is open in Claude Code"
        if file.with_suffix("").exists():
            return "was opened in Claude Code, which keeps files of its own for it"
        return "is open in Claude Code" if is_named_by_program(session_id) else None

    def remove_session(self, session_id: str, path: str) -> None:

        """

        Delete a transcript that a transfer wrote, with its checklist.


        Parameters
        ----------
        session_id : str
            Session to remove.
        path : str
            Path that the transfer reported.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        Path(path).unlink()
        (self._home / "todos" / f"{session_id}-agent-{session_id}.json").unlink(missing_ok=True)

    def find_mentions(self, names: Sequence[str]) -> set[str]:

        """

        Find which file names the sessions of this store mention.


        Parameters
        ----------
        names : Sequence[str]
            File names to look for.


        Returns
        -------
        found : set[str]
            Names that at least one session mentions.


        Raises
        ------
        None.

        """

        return find_in_files((self._home / "projects").rglob("*.jsonl"), names)
