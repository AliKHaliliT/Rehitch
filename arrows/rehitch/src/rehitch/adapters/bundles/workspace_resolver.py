import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from rehitch.adapters.filesystem import normalize_cwd_path, paths_match
from rehitch.domain.interfaces import IWorkspaceResolver
from rehitch.domain.schemas.bundles import GitContextHint, SourceOsId

_SCP_CREDS_RE = re.compile(r"^([^:@/\s]+):([^@/\s]+)@([^:/\s]+:.+)$")


def scrub_remote_url(raw_url: str) -> str:

    """

    Remove embedded usernames, passwords, or tokens from a git remote URL before export.


    Parameters
    ----------
    raw_url : str
        Raw output from `git remote get-url origin`.


    Returns
    -------
    sanitized : str
        Remote URL safe to store inside a portable bundle manifest without leaking credentials.


    Raises
    ------
    None.

    """

    cleaned = raw_url.strip()
    if not cleaned:
        return ""
    if "://" in cleaned:
        parts = urlsplit(cleaned)
        if "@" in parts.netloc:
            host_port = parts.netloc.rsplit("@", 1)[1]
            return urlunsplit((parts.scheme, host_port, parts.path, "", ""))
        return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    scp_match = _SCP_CREDS_RE.match(cleaned)
    if scp_match is not None:
        return f"{scp_match.group(1)}@{scp_match.group(3)}"
    return cleaned


def _run_git_probe(git_bin: str, cwd: str, args: list[str]) -> str | None:
    try:
        proc = subprocess.run(  # noqa: S603  # read-only git metadata probe with literal subcommands and shell=False
            [git_bin, "-C", cwd, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            check=False,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    out = proc.stdout.strip()
    return out or None


class LocalWorkspaceResolver(IWorkspaceResolver):

    """

    Host filesystem and git metadata inspector implementing `IWorkspaceResolver`.


    Usage
    -----
    Instantiate directly or allow `RehitchEngineBuilder` to wire the default instance.
    ```python
    from rehitch.adapters.bundles import LocalWorkspaceResolver

    resolver = LocalWorkspaceResolver()
    hint = resolver.detect_git_context(".")
    ```

    """

    def current_os(self) -> SourceOsId:

        """

        Return the canonical operating system family of the current host.


        Parameters
        ----------
        None.


        Returns
        -------
        os_id : SourceOsId
            One of `"nt"`, `"darwin"`, `"linux"`, or `"unknown"`.


        Raises
        ------
        None.

        """

        if os.name == "nt" or sys.platform == "win32":
            return "nt"
        if sys.platform == "darwin":
            return "darwin"
        if sys.platform.startswith("linux"):
            return "linux"
        return "unknown"

    def detect_git_context(self, cwd: str | None) -> GitContextHint | None:

        """

        Inspect local git metadata for `cwd` and return a credential-scrubbed `GitContextHint`.


        Parameters
        ----------
        cwd : str | None
            Workspace directory path to probe; returns `None` when absent or outside git.


        Returns
        -------
        hint : GitContextHint | None
            Sanitized origin remote, branch, HEAD commit, and repo directory name, or `None`.


        Raises
        ------
        None.

        """

        if not cwd or not self.directory_exists(cwd):
            return None
        git_bin = shutil.which("git")
        if git_bin is None:
            return None
        toplevel = _run_git_probe(git_bin, cwd, ["rev-parse", "--show-toplevel"])
        if toplevel is None:
            return None
        raw_remote = _run_git_probe(git_bin, cwd, ["remote", "get-url", "origin"])
        remote = scrub_remote_url(raw_remote) if raw_remote else None
        raw_branch = _run_git_probe(git_bin, cwd, ["rev-parse", "--abbrev-ref", "HEAD"])
        branch = None if (not raw_branch or raw_branch == "HEAD") else raw_branch
        head_commit = _run_git_probe(git_bin, cwd, ["rev-parse", "HEAD"])
        repo_name = Path(toplevel).name or None
        return GitContextHint(
            remote_url=remote or None,
            branch=branch,
            head_commit=head_commit,
            repo_name=repo_name,
        )

    def directory_exists(self, path: str) -> bool:

        """

        Return `True` when `path` exists as a local directory.


        Parameters
        ----------
        path : str
            Filesystem path string checked for directory existence.


        Returns
        -------
        exists : bool
            `True` when `path` resolves to an existing directory.


        Raises
        ------
        None.

        """

        try:
            return Path(path).expanduser().is_dir()
        except OSError:
            return False

    def ensure_directory(self, path: str) -> str:

        """

        Create `path` and any missing parents, then return its normalized path string.


        Parameters
        ----------
        path : str
            Target local directory path to create.


        Returns
        -------
        normalized : str
            Normalized absolute path string of the ensured directory.


        Raises
        ------
        None.

        """

        target = Path(path).expanduser()
        target.mkdir(parents=True, exist_ok=True)
        return normalize_cwd_path(str(target))

    def normalize_path(self, path: str) -> str:

        """

        Normalize `path` using Rehitch's cross-OS workspace path normalization rules.


        Parameters
        ----------
        path : str
            Raw filesystem path string.


        Returns
        -------
        normalized : str
            Normalized path string without extraneous trailing separators.


        Raises
        ------
        None.

        """

        return normalize_cwd_path(path)

    def paths_match(self, left: str | None, right: str | None) -> bool:

        """

        Compare two workspace directory paths with cross-OS separator and casing normalization.


        Parameters
        ----------
        left : str | None
            First workspace directory path.
        right : str | None
            Second workspace directory path.


        Returns
        -------
        matched : bool
            `True` when both paths identify the same workspace directory.


        Raises
        ------
        None.

        """

        return paths_match(left, right)
