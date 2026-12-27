import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from rehitch.adapters.filesystem import find_program, normalize_cwd_path, paths_match, read_bounded_bytes
from rehitch.core.paths import names_network_path
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.interfaces import IWorkspaceResolver
from rehitch.domain.schemas.bundles import GitContextHint, SourceOsId

_SCP_CREDS_RE = re.compile(r"^([^:@/\s]+):([^@/\s]+)@([^:/\s]+:.+)$")
_MAX_ENV_BYTES = 1_048_576
_ENV_LINE_RE = re.compile(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]{0,100})\s*=(.{0,20000})")
_SECRET_NAME_RE = re.compile(r"(?i)key|secret|token|pass|pwd|credential|auth|dsn|database_url|private|salt")


def _is_env_secret(name: str, value: str) -> bool:
    if len(value) < 6 or value.isdigit() or value.lower() in {"development", "production", "localhost", "changeme"}:
        return False
    if _SECRET_NAME_RE.search(name):
        return True
    is_mixed = any(char.isdigit() for char in value) and any(char.isalpha() for char in value)
    return len(value) >= 20 and is_mixed and "://" not in value and "/" not in value and "\\" not in value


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
        git_bin = find_program("git")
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

    def read_env_values(self, cwd: str | None) -> dict[str, str]:

        """

        Read the values in the `.env` files of a workspace that are secrets by their name or their looks.


        Parameters
        ----------
        cwd : str | None
            Workspace of the session; a network path is not opened.


        Returns
        -------
        values : dict[str, str]
            Value by the name of its variable. They are compared with the session and never leave this process.


        Raises
        ------
        None.

        """

        if not cwd or names_network_path(cwd, self.current_os()):
            return {}
        values: dict[str, str] = {}
        try:
            files = sorted(path for path in Path(cwd).glob(".env*") if path.is_file() and not path.is_symlink())
        except OSError:
            return {}
        for path in files:
            if path.name.lower().endswith((".example", ".sample", ".template", ".dist")):
                continue
            try:
                raw, _ = read_bounded_bytes(path, max_source_bytes=_MAX_ENV_BYTES, reject_symlink=True)
            except CorruptSessionError:
                continue
            for line in raw.decode("utf-8-sig", errors="replace").splitlines():
                match = _ENV_LINE_RE.match(line)
                if match is None:
                    continue
                name, value = match.group(1), match.group(2).strip()
                value = value[1:-1] if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'" else value.split(" #", 1)[0].strip()
                if _is_env_secret(name, value):
                    values[name] = value
        return values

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
