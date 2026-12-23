import json
from collections.abc import Iterator
from types import NoneType
from typing import Annotated, Any, Literal, Union, get_args, get_origin

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import BaseModel

from rehitch.domain.schemas.bundles import BundleManifest
from rehitch.domain.schemas.events import ToolExchangeEvent
from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import VerificationReport

_HOLDERS: tuple[type[BaseModel], ...] = (CanonicalSession, SessionDescriptor, BundleManifest, VerificationReport)
_PATH_FIELDS = {"source_path", "source_relpath", "source_cwd", "cwd", "arcname", "relpath"}


def _as_two_halves(character: str) -> str:
    offset = ord(character) - 0x10000
    return chr(0xD800 + (offset >> 10)) + chr(0xDC00 + (offset & 0x3FF))


def _joined(pieces: list[tuple[str, str]]) -> tuple[str, str]:
    # The bar keeps one piece's half from meeting the next one's, which would make a pair of them.
    return "|".join(raw for raw, _ in pieces), "|".join(mended for _, mended in pieces)


# What a session may hold, beside what the domain must make of it.
_TEXTS = st.lists(
    st.one_of(
        st.text(max_size=8).map(lambda text: (text, text)),
        st.integers(0xD800, 0xDFFF).map(lambda half: (chr(half), "\ufffd")),
        st.characters(min_codepoint=0x10000).map(lambda whole: (_as_two_halves(whole), whole)),
    ),
    max_size=5,
).map(_joined)


def _filled(annotation: Any, text: str, building: tuple[Any, ...] = ()) -> list[Any]:
    """Return one value for each form `annotation` allows, with `text` as every free string in it."""
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is Annotated:
        return _filled(args[0], text, building)
    if origin is Literal:
        return [args[0]]
    if origin is Union:
        return [value for arg in args if arg is not NoneType for value in _filled(arg, text, building)]
    if origin is tuple:
        return [tuple(_filled(args[0], text, building))]
    if annotation is str:
        return [text]
    if not issubclass(annotation, BaseModel):
        return [annotation(1)]
    if annotation in building:
        return []
    fields = annotation.model_fields.items()
    return [annotation(**{name: _filled(f.annotation, text, (*building, annotation))[0] for name, f in fields})]


def _free_strings(value: Any, annotation: Any, name: str = "") -> Iterator[tuple[str, str]]:
    """Yield the field name and value of every string in `value` that is not one of a fixed list."""
    if isinstance(value, BaseModel):
        for field_name, field in type(value).model_fields.items():
            yield from _free_strings(getattr(value, field_name), field.annotation, field_name)
    elif isinstance(value, tuple):
        for item in value:
            yield from _free_strings(item, get_args(annotation)[0], name)
    elif isinstance(value, str) and not any(
        get_origin(form) is Literal for form in (annotation, *get_args(annotation))
    ):
        yield name, value


def _held_arguments(arguments_json: str) -> str:
    return ToolExchangeEvent(
        call_id="c1",
        tool_name="Bash",
        source_harness="claude",
        arguments_json=arguments_json,
        output_text="",
        turn_index=0,
        provenance=ProvenanceRef(source_harness="claude", source_session_id="s1", record_index=0),
    ).arguments_json


@settings(derandomize=True, database=None, max_examples=100)
@given(texts=_TEXTS)
def test_property_every_string_the_domain_holds_encodes_and_only_a_path_stays_exact(
    texts: tuple[str, str],
) -> None:
    raw, mended = texts
    for holder in _HOLDERS:
        (filled,) = _filled(holder, raw)
        filled.model_dump_json().encode("utf-8")
        for name, value in _free_strings(filled, holder):
            assert value == (raw if name in _PATH_FIELDS else mended), name


@settings(derandomize=True, database=None, max_examples=100)
@given(texts=_TEXTS, ascii_only=st.booleans(), indent=st.sampled_from([None, 2]))
def test_property_tool_arguments_lose_their_lone_surrogates_and_nothing_else(
    texts: tuple[str, str],
    ascii_only: bool,
    indent: int | None,
) -> None:
    raw, mended = texts
    written = json.dumps({raw: [raw, 1]}, ensure_ascii=ascii_only, indent=indent)

    held = _held_arguments(written)

    assert json.loads(held) == {mended: [mended, 1]}
    if raw == mended:
        assert held == written


@pytest.mark.parametrize(
    ("written", "held"),
    [
        pytest.param(r'{"a":"x\ud83d"}', r'{"a":"x\ufffd"}', id="lone-first-half"),
        pytest.param(r'{"a":"\uDE00x"}', r'{"a":"\ufffdx"}', id="lone-second-half-in-capitals"),
        pytest.param(r'{"a":"\ud83d\ud83d\ude00"}', r'{"a":"\ufffd\ud83d\ude00"}', id="lone-half-before-a-pair"),
        pytest.param(r'{"a":"\ude00\ud83d"}', r'{"a":"\ufffd\ufffd"}', id="halves-in-the-wrong-order"),
        pytest.param(r'{"a":"\\\ud83d"}', r'{"a":"\\\ufffd"}', id="lone-half-after-an-escaped-backslash"),
        pytest.param(r'{"a":"\\ud83d\ude00"}', r'{"a":"\\ud83d\ufffd"}', id="half-paired-only-with-plain-text"),
        pytest.param(r'{"a":"\\ud83d"}', r'{"a":"\\ud83d"}', id="escaped-backslash-then-plain-text"),
        pytest.param(r'{"a": "\ud83d\ude00\n\u0041"}', r'{"a": "\ud83d\ude00\n\u0041"}', id="no-lone-half"),
        pytest.param('{"a":"\\ud8', '{"a":"\\ud8', id="unfinished-escape"),
    ],
)
def test_escaped_half_is_replaced_only_where_parsing_would_leave_it_alone(written: str, held: str) -> None:
    assert _held_arguments(written) == held
