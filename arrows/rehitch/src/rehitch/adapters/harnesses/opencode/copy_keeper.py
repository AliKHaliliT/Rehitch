from collections.abc import Sequence
from pathlib import Path

from rehitch.adapters.filesystem import find_in_database, find_in_files, is_named_by_program
from rehitch.adapters.harnesses.opencode.cli_bridge import IOpenCodeCliBridge, SubprocessOpenCodeBridge
from rehitch.adapters.harnesses.opencode.db_reader import holds_opencode_session
from rehitch.domain.exceptions import RehitchError
from rehitch.domain.interfaces import ICopyKeeper
from rehitch.domain.schemas.provenance import HarnessId


class OpenCodeCopyKeeper(ICopyKeeper):

    """

    Looks after the sessions Rehitch put into OpenCode's database.

    OpenCode keeps that database open for all sessions at once, so only the command that opened one
    shows that it is in use.

    """

    def __init__(self, opencode_db_path: Path, bundles_dir: Path, cli_bridge: IOpenCodeCliBridge | None = None) -> None:

        """

        Bind the store the sessions are in.


        Parameters
        ----------
        opencode_db_path : Path
            OpenCode's database.
        bundles_dir : Path
            Folder with the bundles that wait to be imported.
        cli_bridge : IOpenCodeCliBridge | None
            Way to run `opencode`; defaults to the command on `PATH`.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._db_path = opencode_db_path
        self._bundles_dir = bundles_dir
        self._cli_bridge = cli_bridge or SubprocessOpenCodeBridge()

    def harness_id(self) -> HarnessId:

        """

        Name the harness.


        Parameters
        ----------
        None.


        Returns
        -------
        harness : HarnessId
            Always `opencode`.


        Raises
        ------
        None.

        """

        return "opencode"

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

        database, mark, session_id = path.rpartition("#")
        return bool(mark) and Path(database) == self._db_path and holds_opencode_session(self._db_path, session_id)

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

        del path
        return "is open in OpenCode" if is_named_by_program(session_id) else None

    def remove_session(self, session_id: str, path: str) -> None:

        """

        Have OpenCode delete a session that a transfer imported.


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
        RehitchError
            When the session is still there afterwards.

        """

        self._cli_bridge.delete_session(session_id)
        if self.holds(path):
            raise RehitchError("`opencode session delete` did not remove it")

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

        found = find_in_database(self._db_path, names)
        return found | find_in_files(self._bundles_dir.glob("*.json"), [name for name in names if name not in found])
