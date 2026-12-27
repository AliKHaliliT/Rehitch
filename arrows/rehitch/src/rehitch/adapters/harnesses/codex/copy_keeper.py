from collections.abc import Sequence
from pathlib import Path

from rehitch.adapters.filesystem import find_in_files, is_file_open, is_named_by_program
from rehitch.domain.interfaces import ICopyKeeper
from rehitch.domain.schemas.provenance import HarnessId


class CodexCopyKeeper(ICopyKeeper):

    """

    Looks after the sessions Rehitch put into Codex's rollout folders.

    """

    def __init__(self, codex_home: Path) -> None:

        """

        Bind the store the sessions are in.


        Parameters
        ----------
        codex_home : Path
            Codex folder (`~/.codex`).


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._home = codex_home

    def harness_id(self) -> HarnessId:

        """

        Name the harness.


        Parameters
        ----------
        None.


        Returns
        -------
        harness : HarnessId
            Always `codex`.


        Raises
        ------
        None.

        """

        return "codex"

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
        return file.is_file() and not file.is_symlink() and file.resolve().is_relative_to((self._home / "sessions").resolve())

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

        in_use = is_file_open(Path(path)) or is_named_by_program(session_id)
        return "is open in Codex" if in_use else None

    def remove_session(self, session_id: str, path: str) -> None:

        """

        Delete a rollout that a transfer wrote. Codex drops a listed session whose file is gone.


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

        folders = (self._home / "sessions", self._home / "archived_sessions")
        return find_in_files((file for folder in folders for file in folder.rglob("*.jsonl*")), names)
