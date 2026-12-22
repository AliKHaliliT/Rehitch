import shutil
import subprocess
from pathlib import Path

from rehitch.adapters.bundles import LocalWorkspaceResolver, scrub_remote_url


def test_scrub_remote_url_strips_embedded_credentials_and_preserves_ssh() -> None:
    assert (
        scrub_remote_url("https://x-access-token:ghs_secret123@github.com/owner/repo.git")
        == "https://github.com/owner/repo.git"
    )
    assert (
        scrub_remote_url("https://token_only@gitlab.example.com/team/project.git?foo=bar")
        == "https://gitlab.example.com/team/project.git"
    )
    assert scrub_remote_url("git@github.com:owner/repo.git") == "git@github.com:owner/repo.git"
    assert scrub_remote_url("alice:supersecret@git.example.com:org/app.git") == "alice@git.example.com:org/app.git"
    assert scrub_remote_url("   ") == ""


def test_local_workspace_resolver_detects_git_repo_and_creates_directory(tmp_path: Path) -> None:
    resolver = LocalWorkspaceResolver()
    assert resolver.current_os() in {"linux", "darwin", "nt", "unknown"}

    non_git = tmp_path / "plain"
    non_git.mkdir()
    assert resolver.directory_exists(str(non_git)) is True
    assert resolver.detect_git_context(str(non_git)) is None

    created = tmp_path / "nested" / "new_workspace"
    assert resolver.directory_exists(str(created)) is False
    ensured = resolver.ensure_directory(str(created))
    assert resolver.directory_exists(ensured) is True
    assert resolver.paths_match(ensured, str(created)) is True

    git_bin = shutil.which("git")
    if git_bin is None:
        return
    def _run_git(*args: str) -> None:
        subprocess.run(  # noqa: S603  # invokes resolved git binary on pytest tmp_path without shell
            [git_bin, "-C", str(repo), *args],
            check=True,
            capture_output=True,
        )

    repo = tmp_path / "sample-repo"
    repo.mkdir()
    _run_git("init", "-b", "main")
    _run_git("config", "user.name", "Tester")
    _run_git("config", "user.email", "tester@example.com")
    _run_git("remote", "add", "origin", "https://user:secret_tok@github.com/org/sample-repo.git")
    (repo / "README.md").write_text("# Sample\n", encoding="utf-8")
    _run_git("add", "README.md")
    _run_git("commit", "-m", "Init")

    hint = resolver.detect_git_context(str(repo))
    assert hint is not None
    assert hint.remote_url == "https://github.com/org/sample-repo.git"
    assert "secret_tok" not in (hint.remote_url or "")
    assert hint.branch == "main"
    assert hint.repo_name == "sample-repo"
    assert hint.head_commit is not None and len(hint.head_commit) == 40
