import os
import re
import sys
from collections.abc import Mapping
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import quote, unquote

from pydantic import BaseModel, ConfigDict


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
    if "ANTIGRAVITY_HOME" not in env_map and platform_name.startswith("linux"):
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
    paths : RehitchPathStrings
        OS-formatted string paths for `rehitch` and all four target harnesses.


    Raises
    ------
    None.

    """

    env_map = os.environ if env is None else env
    effective_os = os.name if os_name is None else os_name
    effective_platform = sys.platform if platform_name is None else platform_name
    if effective_os == "nt" or effective_platform == "win32":
        return _resolve_windows_paths(env_map, home_dir)
    return _resolve_posix_paths(env_map, effective_platform, home_dir)


def resolve_paths(env: Mapping[str, str] | None = None) -> RehitchPaths:

    """

    Resolve host `Path` instances for all configured `rehitch` and harness stores.


    Parameters
    ----------
    env : Mapping[str, str] | None
        Optional environment variable mapping overriding `os.environ`.


    Returns
    -------
    paths : RehitchPaths
        Host filesystem `Path` handles ready for adapter discovery and storage.


    Raises
    ------
    None.

    """

    raw = resolve_path_strings(env=env)
    return RehitchPaths(
        rehitch_data_dir=Path(raw.rehitch_data_dir),
        claude_home=Path(raw.claude_home),
        codex_home=Path(raw.codex_home),
        antigravity_cli_home=Path(raw.antigravity_cli_home),
        antigravity_home=Path(raw.antigravity_home),
        opencode_db_path=Path(raw.opencode_db_path),
        opencode_config_dir=Path(raw.opencode_config_dir),
    )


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

    normalized = path_str.strip()
    if normalized.startswith("\\\\"):
        unc_body = normalized.lstrip("\\").replace("\\", "/")
        parts = unc_body.split("/", 1)
        server = parts[0]
        rest = "/" + quote(parts[1], safe="/:") if len(parts) > 1 else ""
        return f"file://{server}{rest}"
    if re.match(r"^[A-Za-z]:[/\\]", normalized):
        posix_form = "/" + normalized.replace("\\", "/")
        return f"file://{quote(posix_form, safe='/:')}"
    if not normalized.startswith("/"):
        normalized = "/" + normalized.replace("\\", "/")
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

    if not uri.startswith("file://"):
        return uri
    rest = unquote(uri.removeprefix("file://"))
    if not rest.startswith("/"):
        return "\\\\" + rest.replace("/", "\\")
    if re.match(r"^/[A-Za-z]:(?:/|$)", rest):
        return rest[1:].replace("/", "\\")
    return rest


def claude_project_slug(cwd: str) -> str:

    """

    Compute the deterministic Claude Code project directory slug for a workspace path.


    Parameters
    ----------
    cwd : str
        Workspace working directory path normalized by replacing non-alphanumerics with `-`.


    Returns
    -------
    slug : str
        Claude Code project folder name under `<claude_home>/projects/`.


    Raises
    ------
    None.

    """

    return re.sub(r"[^A-Za-z0-9]", "-", cwd) or "-"
