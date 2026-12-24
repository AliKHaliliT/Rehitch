import re
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.adapters.harnesses.claude.native_to_domain import is_claude_local_command_wrapper

_ANY_BLOCK = re.compile(
    r"<(?P<tag>command-name|command-message|command-args|local-command-stdout|local-command-caveat)>.*?</(?P=tag)>",
    re.DOTALL,
)
_PIECES = st.sampled_from(
    ["<command-name>", "</command-name>", "<command-args>", "</command-args>", "<command-other>", " ", "\n", "/usage"]
    + ["<command-name>/usage</command-name>", "<local-command-stdout></local-command-stdout>"]
)


@settings(derandomize=True, database=None, max_examples=1_000)
@given(st.lists(_PIECES, max_size=10).map("".join))
def test_property_a_wrapper_is_text_with_nothing_outside_its_command_blocks(text: str) -> None:
    only_blocks = _ANY_BLOCK.search(text) is not None and not _ANY_BLOCK.sub("", text).strip()
    assert is_claude_local_command_wrapper(text) is only_blocks


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("<command-name>" * 40_000, id="never-closed"),
        pytest.param("<command-name></command-name>" + "<command-args>" * 40_000, id="never-closed-after-a-block"),
        pytest.param("<command-args>" * 40_000 + "</command-name>", id="closed-by-another-tag"),
    ],
)
def test_text_full_of_command_tags_that_nothing_closes_is_judged_without_a_long_search(text: str) -> None:
    started = time.perf_counter()
    assert is_claude_local_command_wrapper(text) is False
    assert time.perf_counter() - started < 5
