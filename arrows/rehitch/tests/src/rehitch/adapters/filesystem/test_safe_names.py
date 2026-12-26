from pathlib import PurePosixPath, PureWindowsPath

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.adapters.filesystem import is_safe_file_name, is_safe_relpath, storable_relpath

_PIECE = st.one_of(st.sampled_from(["..", ".", "/", "\\", "D:", "plan"]), st.characters())


@settings(derandomize=True, database=None, max_examples=300)
@given(name=st.lists(_PIECE, max_size=4).map("".join))
def test_property_a_safe_name_never_leaves_the_folder_it_is_joined_to(name: str) -> None:
    if is_safe_file_name(name):
        for folder in (PureWindowsPath("C:/store/plans"), PurePosixPath("/store/plans")):
            assert (folder / name).parent == folder
            assert (folder / name).name == name


@pytest.mark.parametrize(
    "name",
    ["", ".", "..", "sub\\plan.md", "D:plan.md", "plan.md:stream", "plan\x00.md", "plan\udcff.md"],
)
def test_name_that_is_not_one_plain_file_on_every_os_is_refused(name: str) -> None:
    assert is_safe_file_name(name) is False
    assert is_safe_relpath(name) is False
    assert is_safe_relpath(f"kept/{name}/plan.md") is False


def test_path_with_a_folder_is_a_relpath_and_never_a_file_name() -> None:
    assert is_safe_file_name("sub/plan.md") is False
    assert is_safe_relpath("sub/plan.md") is True


@pytest.mark.parametrize("name", ["MEMORY.md", "notes..old.md", ".hidden", "plan é.md", "agent-sub01.jsonl"])
def test_ordinary_name_is_not_refused(name: str) -> None:
    assert is_safe_file_name(name) is True
    assert is_safe_relpath(f"attachments/{name}") is True


@pytest.mark.parametrize("path", ["/plan.md", "plans/", "plans//plan.md", "../plan.md", "plans/../../plan.md"])
def test_relpath_that_is_rooted_or_climbs_is_refused(path: str) -> None:
    assert is_safe_relpath(path) is False


@pytest.mark.parametrize(
    ("platform", "names", "expected"),
    [
        ("win32", ("what?.md", "aux.log", "end.", "a/b*.txt"), ("what_.md", "_aux.log", "end_", "a/b_.txt")),
        ("win32", ("what?.md", "what*.md"), ("what_.md", "what_~2.md")),
        ("win32", ("Plan.md", "plan.md", "PLAN.md"), ("Plan.md", "plan~2.md", "PLAN~3.md")),
        ("darwin", ("what?.md", "Plan.md", "plan.md"), ("what?.md", "Plan.md", "plan~2.md")),
        ("linux", ("what?.md", "aux.log", "Plan.md", "plan.md"), ("what?.md", "aux.log", "Plan.md", "plan.md")),
    ],
)
def test_names_a_system_cannot_store_become_close_ones(
    platform: str, names: tuple[str, ...], expected: tuple[str, ...]
) -> None:
    taken: set[str] = set()
    assert tuple(storable_relpath(name, taken, platform) for name in names) == expected
