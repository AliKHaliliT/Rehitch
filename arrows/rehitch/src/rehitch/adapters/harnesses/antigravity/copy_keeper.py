import shutil
from collections.abc import Sequence
from pathlib import Path

from rehitch.adapters.filesystem import find_in_database, find_in_files, is_file_open, is_named_by_program
from rehitch.adapters.harnesses.antigravity.brain_io import find_brain_dirs
from rehitch.adapters.harnesses.antigravity.db_installer import forget_conversation
from rehitch.domain.interfaces import ICopyKeeper
from rehitch.domain.schemas.provenance import HarnessId

_TEXT_SUFFIXES = frozenset({".md", ".txt", ".json", ".jsonl"})


class AntigravityCopyKeeper(ICopyKeeper):

    """

    Looks after the conversations Rehitch put into Antigravity's store.

    """

    def __init__(self, antigravity_cli_home: Path, antigravity_home: Path) -> None:

        """

        Bind the store the sessions are in.


        Parameters
        ----------
        antigravity_cli_home : Path
            Folder of the command-line tool (`~/.gemini/antigravity-cli`).
        antigravity_home : Path
            Folder of the desktop editor (`~/.gemini/antigravity`).


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._cli_home = antigravity_cli_home
        self._app_home = antigravity_home

    def harness_id(self) -> HarnessId:

        """

        Name the harness.


        Parameters
        ----------
        None.


        Returns
        -------
        harness : HarnessId
            Always `antigravity`.


        Raises
        ------
        None.

        """

        return "antigravity"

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
        folder = (self._cli_home / "conversations").resolve()
        return file.is_file() and not file.is_symlink() and file.resolve().parent == folder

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
        return "is open in Antigravity" if in_use else None

    def remove_session(self, session_id: str, path: str) -> None:

        """

        Delete a conversation that a transfer wrote, with its brain folder and its entries in both lists.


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

        database = Path(path)
        database.unlink()
        for suffix in ("-wal", "-shm"):
            database.with_name(database.name + suffix).unlink(missing_ok=True)
        for folder in find_brain_dirs(self._cli_home, self._app_home, session_id):
            shutil.rmtree(folder)
        forget_conversation(self._cli_home, session_id)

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

        found: set[str] = set()
        for database in (self._cli_home / "conversations").glob("*.db"):
            found |= find_in_database(database, [name for name in names if name not in found])
        brains = (home / "brain" for home in dict.fromkeys((self._cli_home, self._app_home)))
        notes = (file for brain in brains for file in brain.rglob("*") if file.suffix in _TEXT_SUFFIXES and file.is_file())
        return found | find_in_files(notes, [name for name in names if name not in found])
