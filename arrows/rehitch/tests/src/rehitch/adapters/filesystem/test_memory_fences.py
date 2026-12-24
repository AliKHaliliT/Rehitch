import re
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.adapters.filesystem import drop_memory_fences

_ANY_FENCE = re.compile(
    r"<!--\s*rehitch:begin(?P<attrs>[^>]*)-->.*?<!--\s*rehitch:end\s*-->\s*",
    re.DOTALL,
)
_PIECES = st.sampled_from(
    ["<!--", " ", "\n", "rehitch:begin", "rehitch:end", " mine", "-", "-->", ">", "note"]
    + ["<!--rehitch:begin-->", "<!-- rehitch:begin mine -->", "<!-- rehitch:end -->"]
)


@settings(derandomize=True, database=None, max_examples=1_000)
@given(st.lists(_PIECES, max_size=14).map("".join))
def test_property_exactly_the_closed_fences_are_dropped(text: str) -> None:
    assert drop_memory_fences(text) == _ANY_FENCE.sub("", text)
    assert drop_memory_fences(text, lambda attrs: "mine" in attrs) == _ANY_FENCE.sub(
        lambda fence: "" if "mine" in fence["attrs"] else fence[0], text
    )


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("<!--rehitch:begin-->" * 40_000, id="never-ended"),
        pytest.param("<!--rehitch:begin" * 80_000, id="never-closed"),
        pytest.param("<!--rehitch:begin" * 80_000 + "><!--rehitch:end-->", id="closed-wrongly"),
    ],
)
def test_text_full_of_begin_markers_alone_is_kept_without_a_long_search(text: str) -> None:
    started = time.perf_counter()
    assert drop_memory_fences(text) == text
    assert time.perf_counter() - started < 5
