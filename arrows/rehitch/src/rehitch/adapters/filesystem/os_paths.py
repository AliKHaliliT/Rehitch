import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import quote, unquote

from pydantic import BaseModel, ConfigDict

from rehitch.core.paths import names_network_path
from rehitch.domain.schemas.text import replace_lone_surrogates

_DRIVE_PREFIX_RE = re.compile(r"^[A-Za-z]:(?:[/\\]|$)")
_URI_DRIVE_RE = re.compile(r"^/[A-Za-z]:(?:/|$)")


class RehitchPathStrings(BaseModel):

    """

    Resolved native path strings for all local harness stores and `rehitch` data storage.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    rehitch_data_dir: str
    claude_home: str
    codex_home: str
    antigravity_cli_home: str
    antigravity_home: str
    opencode_db_path: str
    opencode_config_dir: str


class RehitchPaths(BaseModel):

    """

    Resolved `Path` objects bound to the host operating system's filesystem layout.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    rehitch_data_dir: Path
    claude_home: Path
    codex_home: Path
    antigravity_cli_home: Path
    antigravity_home: Path
    opencode_db_path: Path
    opencode_config_dir: Path


def _join_platform(base: str, os_name: str, *parts: str) -> str:
    if os_name == "nt":
        return str(PureWindowsPath(base, *parts))
    return str(PurePosixPath(base, *parts))


def _windows_home(env_map: Mapping[str, str], home_override: str | None) -> str:
    if home_override is not None:
        return home_override
    return env_map.get("USERPROFILE") or str(Path.home())


def _resolve_windows_paths(env_map: Mapping[str, str], home_override: str | None) -> RehitchPathStrings:
    home = _windows_home(env_map, home_override)
    local_app = env_map.get("LOCALAPPDATA") or _join_platform(home, "nt", "AppData", "Local")
    roaming_app = env_map.get("APPDATA") or _join_platform(home, "nt", "AppData", "Roaming")
    return RehitchPathStrings(
        rehitch_data_dir=env_map.get("REHITCH_DATA_HOME") or _join_platform(local_app, "nt", "rehitch"),
        claude_home=env_map.get("CLAUDE_CONFIG_DIR") or _join_platform(home, "nt", ".claude"),
        codex_home=env_map.get("CODEX_HOME") or _join_platform(home, "nt", ".codex"),
        antigravity_cli_home=env_map.get("ANTIGRAVITY_CLI_HOME")
        or _join_platform(home, "nt", ".gemini", "antigravity-cli"),
        antigravity_home=env_map.get("ANTIGRAVITY_HOME")
        or _join_platform(home, "nt", ".gemini", "antigravity"),
        opencode_db_path=env_map.get("OPENCODE_DB_PATH")
        or _join_platform(local_app, "nt", "opencode", "opencode.db"),
        opencode_config_dir=env_map.get("OPENCODE_CONFIG_DIR")
        or _join_platform(roaming_app, "nt", "opencode"),
    )


def _resolve_posix_paths(
    env_map: Mapping[str, str],
    platform_name: str,
    home_override: str | None,
    probe_host_fs: bool,
) -> RehitchPathStrings:
    home = home_override if home_override is not None else env_map.get("HOME") or str(Path.home())
    xdg_data = env_map.get("XDG_DATA_HOME") or _join_platform(home, "posix", ".local", "share")
    xdg_config = env_map.get("XDG_CONFIG_HOME") or _join_platform(home, "posix", ".config")

    if platform_name == "darwin":
        data_default = _join_platform(home, "posix", "Library", "Application Support", "rehitch")
        opencode_db_default = _join_platform(home, "posix", ".local", "share", "opencode", "opencode.db")
        opencode_cfg_default = _join_platform(home, "posix", ".config", "opencode")
    else:
        data_default = _join_platform(xdg_data, "posix", "rehitch")
        opencode_db_default = _join_platform(xdg_data, "posix", "opencode", "opencode.db")
        opencode_cfg_default = _join_platform(xdg_config, "posix", "opencode")

    agy_default = _join_platform(home, "posix", ".gemini", "antigravity")
    jetski_fallback = _join_platform(home, "posix", ".gemini", "jetski")
    if probe_host_fs and not env_map.get("ANTIGRAVITY_HOME") and platform_name.startswith("linux"):
        if not Path(agy_default).exists() and Path(jetski_fallback).exists():
            agy_default = jetski_fallback

    return RehitchPathStrings(
        rehitch_data_dir=env_map.get("REHITCH_DATA_HOME") or data_default,
        claude_home=env_map.get("CLAUDE_CONFIG_DIR") or _join_platform(home, "posix", ".claude"),
        codex_home=env_map.get("CODEX_HOME") or _join_platform(home, "posix", ".codex"),
        antigravity_cli_home=env_map.get("ANTIGRAVITY_CLI_HOME")
        or _join_platform(home, "posix", ".gemini", "antigravity-cli"),
        antigravity_home=env_map.get("ANTIGRAVITY_HOME") or agy_default,
        opencode_db_path=env_map.get("OPENCODE_DB_PATH") or opencode_db_default,
        opencode_config_dir=env_map.get("OPENCODE_CONFIG_DIR") or opencode_cfg_default,
    )


def resolve_path_strings(
    env: Mapping[str, str] | None = None,
    platform_name: str | None = None,
    os_name: str | None = None,
    home_dir: str | None = None,
) -> RehitchPathStrings:

    """

    Resolve Linux, macOS, and Windows store paths using optional injected environment overrides.


    Parameters
    ----------
    env : Mapping[str, str] | None
        Optional environment variable mapping; defaults to `os.environ` at call time.
    platform_name : str | None
        Optional platform identifier override (`linux`, `darwin`, `win32`).
    os_name : str | None
        Optional OS family override (`posix`, `nt`).
    home_dir : str | None
        Optional home directory override used for deterministic multi-OS testing.


    Returns
    -------
    RehitchPathStrings
        OS-formatted string paths for `rehitch` and all four target harnesses.


    Raises
    ------
    None.

    """

    env_map = os.environ if env is None else env
    effective_platform = sys.platform if platform_name is None else platform_name
    if os_name is not None:
        effective_os = os_name
    elif platform_name is not None:
        effective_os = "nt" if platform_name == "win32" else "posix"
    else:
        effective_os = os.name

    if effective_os == "nt" or effective_platform == "win32":
        return _resolve_windows_paths(env_map, home_dir)
    probe_host_fs = home_dir is None and platform_name is None and os_name is None
    return _resolve_posix_paths(env_map, effective_platform, home_dir, probe_host_fs)


def resolve_paths(env: Mapping[str, str] | None = None) -> RehitchPaths:

    """

    Resolve host `Path` instances for all configured `rehitch` and harness stores.


    Parameters
    ----------
    env : Mapping[str, str] | None
        Optional environment variable mapping overriding `os.environ`.


    Returns
    -------
    RehitchPaths
        Host filesystem `Path` handles ready for adapter discovery and storage.


    Raises
    ------
    None.

    """

    raw = resolve_path_strings(env=env)
    return RehitchPaths(
        rehitch_data_dir=Path(raw.rehitch_data_dir).expanduser(),
        claude_home=Path(raw.claude_home).expanduser(),
        codex_home=Path(raw.codex_home).expanduser(),
        antigravity_cli_home=Path(raw.antigravity_cli_home).expanduser(),
        antigravity_home=Path(raw.antigravity_home).expanduser(),
        opencode_db_path=Path(raw.opencode_db_path).expanduser(),
        opencode_config_dir=Path(raw.opencode_config_dir).expanduser(),
    )


def normalize_cwd_path(path_str: str) -> str:

    """

    Normalize a workspace directory string for consistent cross-OS matching and persistence.

    A network path is normalized as text alone, because resolving one connects to its host.


    Parameters
    ----------
    path_str : str
        Raw working directory path (relative, tilde-prefixed, symlinked, or trailing-slashed).


    Returns
    -------
    normalized : str
        Normalized workspace path string without extraneous trailing separators.


    Raises
    ------
    None.

    """

    if not path_str:
        return ""
    is_foreign_windows_path = os.name != "nt" and (
        path_str.startswith("\\\\") or _DRIVE_PREFIX_RE.match(path_str) is not None
    )
    if names_network_path(path_str) or is_foreign_windows_path:
        cleaned = path_str.replace("/", "\\")
        if re.fullmatch(r"[A-Za-z]:\\*", cleaned):
            return cleaned[:2] + "\\"
        return cleaned.rstrip("\\")
    expanded = Path(path_str).expanduser()
    try:
        resolved = expanded.resolve()
        result = str(resolved)
    except OSError:
        result = os.path.normpath(str(expanded))
    if result not in {"/", "\\"} and not re.fullmatch(r"[A-Za-z]:\\", result):
        result = result.rstrip("/\\")
    return result


def paths_match(left: str | None, right: str | None) -> bool:

    """

    Compare two workspace directory paths after normalizing separators, symlinks, and casing.


    Parameters
    ----------
    left : str | None
        First workspace path string.
    right : str | None
        Second workspace path string.


    Returns
    -------
    matched : bool
        `True` when both paths refer to the same normalized workspace directory.


    Raises
    ------
    None.

    """

    if not left or not right:
        return False
    norm_left = normalize_cwd_path(left)
    norm_right = normalize_cwd_path(right)
    if os.name == "nt" or _DRIVE_PREFIX_RE.match(norm_left) or _DRIVE_PREFIX_RE.match(norm_right):
        return norm_left.replace("/", "\\").lower() == norm_right.replace("/", "\\").lower()
    return norm_left == norm_right


def path_to_file_uri(path_str: str) -> str:

    """

    Encode a POSIX, Windows drive, or UNC filesystem path into a canonical `file://` URI.


    Parameters
    ----------
    path_str : str
        POSIX path, Windows drive-letter path, or UNC network share path.


    Returns
    -------
    uri : str
        Percent-encoded `file://` URI matching cross-platform harness expectations.


    Raises
    ------
    None.

    """

    if not path_str:
        return ""
    # Percent-encoding goes through UTF-8, which has no form for a lone surrogate.
    path_str = replace_lone_surrogates(path_str)
    if path_str.startswith("\\\\"):
        unc_body = path_str.lstrip("\\").replace("\\", "/")
        parts = unc_body.split("/", 1)
        server = parts[0]
        rest = "/" + quote(parts[1], safe="/:") if len(parts) > 1 else ""
        return f"file://{server}{rest}"
    if _DRIVE_PREFIX_RE.match(path_str):
        posix_form = "/" + path_str.replace("\\", "/")
        if len(posix_form) == 3:
            posix_form += "/"
        return f"file://{quote(posix_form, safe='/:')}"
    normalized = path_str if path_str.startswith("/") else "/" + path_str.replace("\\", "/")
    return f"file://{quote(normalized, safe='/:')}"


def file_uri_to_path(uri: str) -> str:

    """

    Decode a `file://` URI back into a host-compatible POSIX or Windows filesystem path.


    Parameters
    ----------
    uri : str
        URI string beginning with `file://` or an already plain filesystem path.


    Returns
    -------
    path : str
        Decoded filesystem path string preserving drive letters and UNC prefixes.


    Raises
    ------
    None.

    """

    if not uri[:7].lower() == "file://":
        return uri
    rest = unquote(uri[7:])
    if rest.lower().startswith("localhost/"):
        rest = rest[len("localhost") :]
    if not rest.startswith("/"):
        return "\\\\" + rest.replace("/", "\\")
    if _URI_DRIVE_RE.match(rest):
        return rest[1:].replace("/", "\\")
    return rest


def claude_project_slug(cwd: str) -> str:

    """

    Compute the deterministic Claude Code project directory slug for a workspace path.


    Parameters
    ----------
    cwd : str
        Workspace working directory path normalized by stripping trailing slashes and replacing non-alphanumerics with `-`.


    Returns
    -------
    slug : str
        Claude Code project folder name under `<claude_home>/projects/`.


    Raises
    ------
    None.

    """

    trimmed = cwd.rstrip("/\\") if len(cwd) > 1 else cwd
    return re.sub(r"[^A-Za-z0-9]", "-", trimmed) or "-"
