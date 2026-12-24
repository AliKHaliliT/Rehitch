import ast
import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.core.json_text import MAX_JSON_DEPTH, load_json

PACKAGE_ROOT = Path(__file__).resolve().parents[5] / "src" / "rehitch"


def _nested(depth: int) -> str:
    return "[" * depth + "]" * depth


@pytest.mark.parametrize(
    "text",
    [
        pytest.param("{", id="cut off"),
        pytest.param(_nested(MAX_JSON_DEPTH + 1), id="one level too deep"),
        pytest.param('{"a":' * 300 + "1" + "}" * 300, id="deep objects"),
        pytest.param(_nested(200_000), id="deeper than Python recurses"),
        pytest.param('{"n": ' + "9" * 5_000 + "}", id="number of 5,000 digits"),
    ],
)
def test_text_that_cannot_be_used_raises_the_one_error_callers_expect(text: str) -> None:
    with pytest.raises(json.JSONDecodeError):
        load_json(text)


def test_deepest_allowed_text_and_many_shallow_brackets_are_read() -> None:
    assert json.dumps(load_json(_nested(MAX_JSON_DEPTH))).count("[") == MAX_JSON_DEPTH
    assert load_json("[" + ",".join(["[]"] * 1_000) + "]") == [[]] * 1_000
    assert load_json(json.dumps("[" * 1_000)) == "[" * 1_000


_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(max_size=6),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=4), inner, max_size=3),
    max_leaves=12,
)


@settings(derandomize=True, database=None, max_examples=100)
@given(_JSON)
def test_property_ordinary_json_reads_as_it_always_did(value: object) -> None:
    text = json.dumps(value)
    assert load_json(text) == json.loads(text)


def test_every_module_reads_json_through_load_json() -> None:
    callers = {
        path.relative_to(PACKAGE_ROOT).as_posix()
        for path in PACKAGE_ROOT.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        if isinstance(node, ast.Attribute) and node.attr in {"loads", "JSONDecoder"}
    }
    assert callers == {"core/json_text/loading.py"}
