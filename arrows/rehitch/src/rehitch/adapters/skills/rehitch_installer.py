import os
import tempfile
from pathlib import Path

from rehitch.adapters.filesystem import RehitchPaths, resolve_paths
from rehitch.domain.exceptions import RehitchError
from rehitch.domain.interfaces import ISkillInstaller
from rehitch.domain.schemas.provenance import HarnessId

REHITCH_SKILL_SENTINEL = "<!-- managed-by: rehitch-skill-v1 -->"


def _render_skill_body(harness: HarnessId) -> str:
    return f"""---
name: rehitch
description: Hand off this session to another local AI coding harness (claude, codex, antigravity, or opencode) with full chronological provenance.
---

{REHITCH_SKILL_SENTINEL}

When the user invokes `/rehitch` (for example `/rehitch codex` or `/rehitch claude`):

1. Identify the destination harness (`claude`, `codex`, `antigravity`, or `opencode`).
2. Execute:
   `rehitch transfer --latest --from {harness} --cwd "<current workspace>" --to <target> --exclude-current-turn`
3. Output only the returned resume command so the user can launch it cleanly.
"""


def _has_symlink_component(path: Path, stop_root: Path) -> bool:
    curr = path
    while True:
        if curr.is_symlink():
            return True
        if curr == stop_root or curr == curr.parent:
            return False
        curr = curr.parent


def _write_text_atomic(target: Path, text: str) -> None:
    tmp_path: Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=str(target.parent),
            prefix=".rehitch-skill-",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(text.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        if os.name != "nt":
            os.chmod(tmp_path, 0o600)
        tmp_path.replace(target)
        tmp_path = None
    except OSError as exc:
        raise RehitchError(f"Failed writing managed skill file {target}: {exc}") from exc
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


class RehitchSkillInstaller(ISkillInstaller):

    """

    Managed installer creating and safely uninstalling `/rehitch` `SKILL.md` files across harnesses.


    Usage
    -----
    Instantiate with resolved host paths and call `install_all` or
    `uninstall_all`; unmanaged user files lacking the sentinel comment stay untouched.
    ```python
    from rehitch.adapters.skills import RehitchSkillInstaller

    installer = RehitchSkillInstaller()
    actions = installer.install_all(dry_run=True)
    ```

    """

    def __init__(self, paths: RehitchPaths | None = None) -> None:

        """

        Configure destination store paths for managed skill installation.


        Parameters
        ----------
        paths : RehitchPaths | None
            Resolved host paths across all four harnesses; defaults to `resolve_paths()` when omitted.


        Returns
        -------
        None.


        Raises
        ------
        None.

        """

        self._paths = paths

    def _targets(self) -> tuple[tuple[HarnessId, Path, Path], ...]:
        resolved = self._paths if self._paths is not None else resolve_paths()
        return (
            ("claude", resolved.claude_home, resolved.claude_home / "skills" / "rehitch" / "SKILL.md"),
            ("antigravity", resolved.antigravity_home.parent, resolved.antigravity_home.parent / "skills" / "rehitch" / "SKILL.md"),
            ("codex", resolved.codex_home, resolved.codex_home / "skills" / "rehitch" / "SKILL.md"),
            ("opencode", resolved.opencode_config_dir, resolved.opencode_config_dir / "skills" / "rehitch" / "SKILL.md"),
        )

    def install_all(self, dry_run: bool) -> list[tuple[HarnessId, str, str]]:

        """

        Install managed `/rehitch/SKILL.md` files atomically across all four harness configuration roots.


        Parameters
        ----------
        dry_run : bool
            Report planned actions without writing files to disk.


        Returns
        -------
        actions : list[tuple[HarnessId, str, str]]
            Per-harness `(harness_id, skill_path, status)` summary tuples.


        Raises
        ------
        RehitchError
            When atomic skill installation encounters an OS write failure.

        """

        results: list[tuple[HarnessId, str, str]] = []
        for harness, root, path in self._targets():
            body = _render_skill_body(harness)
            if _has_symlink_component(path, root) or path.is_dir():
                results.append((harness, str(path), "skipped_unmanaged"))
                continue
            if path.exists():
                try:
                    existing = path.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:
                    raise RehitchError(f"Failed reading existing skill file {path}: {exc}") from exc
                if REHITCH_SKILL_SENTINEL not in existing:
                    results.append((harness, str(path), "skipped_unmanaged"))
                    continue
                if existing == body:
                    results.append((harness, str(path), "unchanged"))
                    continue
            if dry_run:
                results.append((harness, str(path), "would_install"))
            else:
                _write_text_atomic(path, body)
                results.append((harness, str(path), "installed"))
        return results

    def uninstall_all(self, dry_run: bool) -> list[tuple[HarnessId, str, str]]:

        """

        Remove only `/rehitch/SKILL.md` files carrying `rehitch`'s exact management sentinel.


        Parameters
        ----------
        dry_run : bool
            Report planned removals without unlinking files from disk.


        Returns
        -------
        actions : list[tuple[HarnessId, str, str]]
            Per-harness `(harness_id, skill_path, status)` summary tuples.


        Raises
        ------
        RehitchError
            When unlinking a managed skill file encounters an OS failure.

        """

        results: list[tuple[HarnessId, str, str]] = []
        for harness, root, path in self._targets():
            if _has_symlink_component(path, root) or path.is_dir():
                results.append((harness, str(path), "skipped_unmanaged"))
                continue
            if not path.exists():
                results.append((harness, str(path), "absent"))
                continue
            try:
                existing = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                raise RehitchError(f"Failed reading existing skill file {path}: {exc}") from exc
            if REHITCH_SKILL_SENTINEL not in existing:
                results.append((harness, str(path), "skipped_unmanaged"))
                continue
            if dry_run:
                results.append((harness, str(path), "would_remove"))
            else:
                try:
                    path.unlink()
                except OSError as exc:
                    raise RehitchError(f"Failed removing managed skill file {path}: {exc}") from exc
                try:
                    path.parent.rmdir()
                except OSError:
                    pass
                results.append((harness, str(path), "removed"))
        return results
