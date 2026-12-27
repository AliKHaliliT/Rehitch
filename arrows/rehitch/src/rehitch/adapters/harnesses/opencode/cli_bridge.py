import subprocess
from pathlib import Path
from typing import Protocol, runtime_checkable

from rehitch.adapters.filesystem import find_program, program_env
from rehitch.domain.exceptions import CorruptSessionError


_IMPORTED_LINE = "Imported session: "


def _strip_json_preamble(stdout_text: str) -> str:
    stripped = stdout_text.strip()
    start = stripped.find("{")
    if start > 0:
        return stripped[start:]
    return stripped


@runtime_checkable
class IOpenCodeCliBridge(Protocol):

    """

    Subprocess seam wrapping OpenCode public CLI import, export, and version detection.

    """

    def detect_version(self) -> str | None:

        """

        Return detected OpenCode CLI version or `None`.


        Parameters
        ----------
        None.


        Returns
        -------
        version : str | None
            CLI version string when available.


        Raises
        ------
        None.

        """

        ...

    def import_bundle(self, bundle_path: Path, directory: str) -> None:

        """

        Import standalone OpenCode bundle JSON via CLI.


        Parameters
        ----------
        bundle_path : Path
            Bundle file to import.
        directory : str
            Workspace folder the session is stored under.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        ...

    def export_bundle(self, session_id: str) -> str:

        """

        Export standalone OpenCode bundle JSON by session identifier.


        Parameters
        ----------
        session_id : str
            Session ID (`ses_...`) to export.


        Returns
        -------
        bundle_json : str
            Exported OpenCode JSON bundle text.


        Raises
        ------
        None.

        """

        ...

    def delete_session(self, session_id: str) -> None:

        """

        Delete a stored session with its child sessions, as far as that works.


        Parameters
        ----------
        session_id : str
            Session ID (`ses_...`) to delete.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        ...


class SubprocessOpenCodeBridge(IOpenCodeCliBridge):

    """

    Default OpenCode CLI bridge invoking `opencode` without shell expansion.

    """

    def __init__(self, search_path: str | None = None) -> None:

        """

        Choose where the `opencode` command is looked up.


        Parameters
        ----------
        search_path : str | None
            Folders to search, in the form of `PATH`; defaults to `PATH` itself.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._search_path = search_path

    def _binary(self) -> str | None:
        return find_program("opencode", self._search_path)

    def _safe_env(self) -> dict[str, str]:
        return program_env(OPENCODE_DISABLE_AUTOUPDATE="true")

    def detect_version(self) -> str | None:

        """

        Return `opencode --version` text when the CLI binary is available on `PATH`.


        Parameters
        ----------
        None.


        Returns
        -------
        version : str | None
            First stdout version line or `None` when absent/failing.


        Raises
        ------
        None.

        """

        binary = self._binary()
        if binary is None:
            return None
        try:
            proc = subprocess.run(  # noqa: S603  # user-configured harness binary executed without a shell
                [binary, "--version"],
                env=self._safe_env(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                check=False,
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().splitlines()[0]
        return None

    def import_bundle(self, bundle_path: Path, directory: str) -> None:

        """

        Import a standalone OpenCode v2 bundle into the active store via `opencode session import`.


        Parameters
        ----------
        bundle_path : Path
            Filesystem path to the validated standalone OpenCode JSON bundle.
        directory : str
            Workspace folder the session is stored under. OpenCode ignores the one recorded in the bundle.


        Returns
        -------
        None.


        Raises
        ------
        CorruptSessionError
            When OpenCode CLI binary is missing, times out, exits with a non-zero status, or stores nothing.

        """

        binary = self._binary()
        if binary is None:
            raise CorruptSessionError("OpenCode CLI binary is not available for standalone import.")
        try:
            proc = subprocess.run(  # noqa: S603  # user-configured harness binary executed without a shell
                [binary, "session", "import", "--standalone", "--directory", directory, str(bundle_path)],
                env=self._safe_env(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                check=False,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CorruptSessionError(f"opencode session import failed to execute: {exc}") from exc
        # A refused import, because a session or message ID is taken, still exits with zero.
        if proc.returncode != 0 or _IMPORTED_LINE not in proc.stdout:
            raise CorruptSessionError(
                f"opencode session import failed ({proc.returncode}): {proc.stderr.strip()}"
            )

    def export_bundle(self, session_id: str) -> str:

        """

        Export a stored OpenCode session via `opencode session export --standalone`.


        Parameters
        ----------
        session_id : str
            Imported OpenCode session identifier (`ses_...`).


        Returns
        -------
        bundle_json : str
            Exported OpenCode standalone JSON bundle text.


        Raises
        ------
        CorruptSessionError
            When OpenCode CLI binary is missing, times out, or export exits with a non-zero status.

        """

        binary = self._binary()
        if binary is None:
            raise CorruptSessionError("OpenCode CLI binary is not available for standalone export.")
        try:
            proc = subprocess.run(  # noqa: S603  # user-configured harness binary executed without a shell
                [binary, "session", "export", "--standalone", session_id],
                env=self._safe_env(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                check=False,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CorruptSessionError(f"opencode session export failed to execute: {exc}") from exc
        if proc.returncode != 0 or not proc.stdout.strip():
            raise CorruptSessionError(
                f"opencode session export failed ({proc.returncode}): {proc.stderr.strip()}"
            )
        return _strip_json_preamble(proc.stdout)

    def delete_session(self, session_id: str) -> None:

        """

        Delete a session and its child sessions through `opencode session delete`, without a word when that fails.


        Parameters
        ----------
        session_id : str
            OpenCode session identifier (`ses_...`) to delete.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        binary = self._binary()
        if binary is None:
            return
        try:
            subprocess.run(  # noqa: S603  # user-configured harness binary executed without a shell
                [binary, "session", "delete", session_id],
                env=self._safe_env(),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                shell=False,
                check=False,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired):
            return
