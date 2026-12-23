import ntpath

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.core.paths import names_network_path

_SLASH = st.sampled_from("\\/")


@settings(derandomize=True, database=None, max_examples=80)
@given(first=_SLASH, second=_SLASH, rest=st.text(max_size=24))
def test_property_a_share_in_either_slash_style_is_a_network_path_on_windows_alone(
    first: str, second: str, rest: str
) -> None:
    path = f"{first}{second}{rest}"
    assert names_network_path(path, "nt") is True
    assert names_network_path(path, "posix") is False
    assert names_network_path(path, "linux") is False
    assert names_network_path(path, "darwin") is False


@settings(derandomize=True, database=None, max_examples=200)
@given(path=st.text(alphabet="\\/?.:aCUN", max_size=12))
def test_property_no_share_that_python_itself_recognizes_is_missed(path: str) -> None:
    drive = ntpath.splitroot(path)[0]
    if drive.startswith(("\\", "/")):
        assert names_network_path(path, "nt") is True


@pytest.mark.parametrize(
    "path",
    [
        r"\\?\UNC\localhost\share",
        r"\\.\UNC\localhost\share",
        r"\??\UNC\localhost\share",
        "/??/UNC/localhost/share",
    ],
)
def test_device_prefix_that_reaches_a_share_is_not_missed(path: str) -> None:
    assert names_network_path(path, "nt") is True


@pytest.mark.parametrize(
    "path",
    ["", "\\", "C:\\Work\\proj", "C:/Work//proj", "D:proj", "\\Work", "/workspace/demo", "~/proj", "..\\proj", r"\?x"],
)
def test_local_path_is_not_taken_for_a_network_path(path: str) -> None:
    assert names_network_path(path, "nt") is False
