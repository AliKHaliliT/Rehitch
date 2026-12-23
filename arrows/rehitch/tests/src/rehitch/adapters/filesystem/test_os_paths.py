from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.adapters.filesystem import (
    claude_project_slug,
    file_uri_to_path,
    path_to_file_uri,
    resolve_path_strings,
)


def test_resolve_paths_across_linux_macos_and_windows() -> None:
    linux = resolve_path_strings(
        env={"HOME": "/home/alice", "XDG_DATA_HOME": "/home/alice/.xdg-data"},
        platform_name="linux",
        os_name="posix",
        home_dir="/home/alice",
    )
    assert linux.rehitch_data_dir == "/home/alice/.xdg-data/rehitch"
    assert linux.claude_home == "/home/alice/.claude"
    assert linux.opencode_db_path == "/home/alice/.xdg-data/opencode/opencode.db"

    mac = resolve_path_strings(
        env={"HOME": "/Users/alice"},
        platform_name="darwin",
        os_name="posix",
        home_dir="/Users/alice",
    )
    assert mac.rehitch_data_dir == "/Users/alice/Library/Application Support/rehitch"
    assert mac.opencode_db_path == "/Users/alice/.local/share/opencode/opencode.db"

    win = resolve_path_strings(
        env={
            "USERPROFILE": r"C:\Users\alice",
            "LOCALAPPDATA": r"C:\Users\alice\AppData\Local",
            "APPDATA": r"C:\Users\alice\AppData\Roaming",
        },
        platform_name="win32",
        os_name="nt",
        home_dir=r"C:\Users\alice",
    )
    assert win.rehitch_data_dir == r"C:\Users\alice\AppData\Local\rehitch"
    assert win.claude_home == r"C:\Users\alice\.claude"
    assert win.opencode_db_path == r"C:\Users\alice\AppData\Local\opencode\opencode.db"
    assert win.opencode_config_dir == r"C:\Users\alice\AppData\Roaming\opencode"

    override = resolve_path_strings(
        env={"CLAUDE_CONFIG_DIR": "/custom/claude", "CODEX_HOME": "/custom/codex"},
        platform_name="linux",
        os_name="posix",
        home_dir="/home/alice",
    )
    assert override.claude_home == "/custom/claude"
    assert override.codex_home == "/custom/codex"


def test_uri_and_claude_slug_codecs() -> None:
    assert path_to_file_uri("/repo/my project") == "file:///repo/my%20project"
    assert file_uri_to_path("file:///repo/my%20project") == "/repo/my project"
    assert path_to_file_uri(r"C:\Users\Alice Smith\app") == "file:///C:/Users/Alice%20Smith/app"
    assert file_uri_to_path("file:///C:/Users/Alice%20Smith/app") == r"C:\Users\Alice Smith\app"
    assert claude_project_slug("/home/alice/my-repo_1") == "-home-alice-my-repo-1"


@settings(derandomize=True, database=None, max_examples=80)
@given(
    segments=st.lists(
        st.text(
            alphabet=st.characters(whitelist_categories=("Ll", "Lu"), whitelist_characters=" _-0123456789"),
            min_size=1,
            max_size=16,
        ).filter(lambda s: s.strip() != ""),
        min_size=1,
        max_size=4,
    )
)
def test_property_file_uri_round_trips_posix_and_windows_drives(segments: list[str]) -> None:
    posix_path = "/" + "/".join(segments)
    assert file_uri_to_path(path_to_file_uri(posix_path)) == posix_path

    win_path = "C:\\" + "\\".join(segments)
    assert file_uri_to_path(path_to_file_uri(win_path)) == win_path


def test_platform_override_localhost_uri_trailing_slash_and_paths_match() -> None:
    from rehitch.adapters.filesystem import paths_match

    linux_from_platform_only = resolve_path_strings(
        env={"HOME": "/home/bob"},
        platform_name="linux",
        home_dir="/home/bob",
    )
    assert linux_from_platform_only.claude_home == "/home/bob/.claude"
    assert file_uri_to_path("file://localhost/home/bob/my%20repo") == "/home/bob/my repo"
    assert claude_project_slug("/workspace/demo/") == "-workspace-demo"
    assert paths_match("/workspace/demo/", "/workspace/demo")
    assert not paths_match("/workspace/demo", "/workspace/demo2")


def test_file_uri_of_an_undecodable_path_shows_the_replacement_character() -> None:
    assert path_to_file_uri("/work-\udce9") == "file:///work-%EF%BF%BD"
