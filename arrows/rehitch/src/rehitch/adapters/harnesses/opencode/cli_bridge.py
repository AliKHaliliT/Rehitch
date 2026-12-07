import os
import shutil
import subprocess
from pathlib import Path
from typing import Protocol, runtime_checkable

from rehitch.domain.exceptions import CorruptSessionError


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

    def import_bundle(self, bundle_path: Path) -> None:

        """

        Import standalone OpenCode bundle JSON via CLI.


        Parameters
        ----------
        bundle_path : Path
            Bundle file to import.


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


class SubprocessOpenCodeBridge(IOpenCodeCliBridge):

    """

    Default OpenCode CLI bridge invoking `opencode` without shell expansion.

    """

    def _binary(self) -> str | None:
        return shutil.which("opencode")

    def _safe_env(self) -> dict[str, str]:
        return {**os.environ, "OPENCODE_DISABLE_AUTO_UPDATE": "true"}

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
        proc = subprocess.run(  # noqa: S603  # user-configured harness binary executed without a shell
            [binary, "--version"],
            env=self._safe_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().splitlines()[0]
        return None

    def import_bundle(self, bundle_path: Path) -> None:

        """

        Import a standalone OpenCode v2 bundle into the active store via `opencode session import`.


        Parameters
        ----------
        bundle_path : Path
            Filesystem path to the validated standalone OpenCode JSON bundle.


        Returns
        -------
        None.


        Raises
        ------
        CorruptSessionError
            When OpenCode CLI binary is missing or exits with a non-zero status.

        """

        binary = self._binary()
        if binary is None:
            raise CorruptSessionError("OpenCode CLI binary is not available for standalone import.")
        proc = subprocess.run(  # noqa: S603  # user-configured harness binary executed without a shell
            [binary, "session", "import", str(bundle_path), "--standalone"],
            env=self._safe_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            check=False,
        )
        if proc.returncode != 0:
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
            When OpenCode CLI binary is missing or export exits with a non-zero status.

        """

        binary = self._binary()
        if binary is None:
            raise CorruptSessionError("OpenCode CLI binary is not available for standalone export.")
        proc = subprocess.run(  # noqa: S603  # user-configured harness binary executed without a shell
            [binary, "session", "export", session_id, "--standalone"],
            env=self._safe_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            raise CorruptSessionError(
                f"opencode session export failed ({proc.returncode}): {proc.stderr.strip()}"
            )
        return proc.stdout
