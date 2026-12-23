from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.adapters.filesystem import path_verdict

POSIX = "/work/client-b/api"
WINDOWS = "D:\\Projects\\Client B\\api"


@pytest.mark.parametrize(
    ("text", "cwd"),
    [
        ("Rules for /work/client-b/api.", POSIX),
        ("- summary.md (cwd=/work/client-b/api, rollout_path=/home/me/.codex/x.jsonl)", POSIX),
        ("See `/work/client-b/api/src/main.py:12`", POSIX),
        ("file:///work/client-b/api/src", POSIX),
        ("Both /work/client-a/api and /work/client-b/api use it.", POSIX),
        ("cwd=D:\\Projects\\Client B\\api\\src", WINDOWS),
        ("cwd=d:/projects/client b/API", WINDOWS),
        ('{"cwd": "D:\\\\Projects\\\\Client B\\\\api"}', WINDOWS),
        ("file:///D:/Projects/Client%20B/api/src", WINDOWS),
    ],
)
def test_text_that_names_the_workspace_or_a_path_inside_it_belongs_to_it(text: str, cwd: str) -> None:
    assert path_verdict(text, cwd) is True


@pytest.mark.parametrize(
    ("text", "cwd"),
    [
        ("The api in /work/client-a/api needs a token.", POSIX),
        ("api: see /work/client-a/web", POSIX),
        ("api: see ~/client-a/web", POSIX),
        ("api: D:\\Projects\\Client A\\api", POSIX),
        ("/work/client-b/api-v2 is another project", POSIX),
        ("/work/client-b/api.old is another project", POSIX),
        ("/mnt/work/client-b/api is another disk", POSIX),
        ("cwd=D:\\Projects\\Client A\\api", WINDOWS),
        ("file:///D:/Projects/Client%20A/api", WINDOWS),
    ],
)
def test_text_that_names_only_another_place_does_not(text: str, cwd: str) -> None:
    assert path_verdict(text, cwd) is False


@pytest.mark.parametrize(
    "text",
    [
        "The api needs a token.",
        "Run /compact, then api/src/main.py and and/or.",
        "https://github.com/client/api/issues",
        "api writes to /tmp/api/x and calls /usr/bin/git",
        "api reads ~/.codex/sessions/x and /home/me/.claude/projects/y",
        "api runs C:\\Program Files\\nodejs\\node.exe",
        "The monorepo is /work/client-b",
    ],
)
def test_text_without_a_path_to_a_project_decides_nothing(text: str) -> None:
    assert path_verdict(text, POSIX) is None


def test_workspace_written_from_the_home_folder_is_recognized() -> None:
    cwd = str(Path.home() / "code" / "client-b" / "api")
    assert path_verdict("Rules for ~/code/client-b/api", cwd) is True
    assert path_verdict("Rules for ~/code/client-a/api", cwd) is False


_NAME = st.text(alphabet="abcxyz-_. ", min_size=1, max_size=8).map(str.strip).filter(lambda name: name.strip(". "))


@settings(derandomize=True, database=None, max_examples=150)
@given(st.lists(_NAME, min_size=1, max_size=4), st.sampled_from(["/", "D:\\"]))
def test_property_a_workspace_is_recognized_under_its_own_path(names: list[str], root: str) -> None:
    cwd = root + ("\\" if root == "D:\\" else "/").join(["zone", *names])
    assert path_verdict(f"Notes for `{cwd}`, kept short.", cwd) is True
