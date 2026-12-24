import re
import time

from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.facade.cli.plain_text import plain_json, plain_line

HIDING = [*range(0x20), *range(0x7F, 0xA0), *range(0x2028, 0x202F), *range(0x2066, 0x206A)]


@settings(derandomize=True, database=None, max_examples=120)
@given(st.text(alphabet=st.one_of(st.characters(), st.sampled_from([chr(code) for code in HIDING]))))
def test_property_a_plain_line_shows_everything_on_one_line(text: str) -> None:
    line = plain_line(text)
    assert not {ord(char) for char in line} & set(HIDING)
    assert len(line.splitlines()) <= 1


@settings(derandomize=True, database=None, max_examples=60)
@given(st.text(alphabet=st.characters(codec="utf-8", exclude_categories=["C", "Zl", "Zp"])))
def test_property_ordinary_text_is_printed_as_it_is(text: str) -> None:
    assert plain_line(text) == text


def test_escape_sequences_become_visible_and_line_breaks_become_spaces() -> None:
    assert plain_line("Fix it\r\n  \x1b[2Jnow\x07") == "Fix it \\x1b[2Jnow\\x07"
    assert plain_line("C:\\My  Docs\tnotes") == "C:\\My  Docs notes"
    assert plain_line("a\u202egnp.exe") == "a\\u202egnp.exe"
    assert plain_line("می\u200cخواهم\u200f 👩\u200d💻") == "می\u200cخواهم\u200f 👩\u200d💻"


def test_json_keeps_its_layout_and_its_values() -> None:
    printed = '{\n  "title": "a\u202eb\x9bm"\n}'
    assert plain_json(printed) == '{\n  "title": "a\\u202eb\\u009bm"\n}'


_ANY_BREAK = re.compile(r"\s*[\t-\r\x1c-\x1f\x85\u2028\u2029]\s*")


@settings(derandomize=True, database=None, max_examples=300)
@given(st.text(alphabet=" \u3000\t\r\n\x1f\x85\u2028ab", max_size=12))
def test_property_a_line_break_takes_the_blanks_around_it_along(text: str) -> None:
    assert plain_line(text) == _ANY_BREAK.sub(" ", text)


def test_text_with_a_long_gap_in_it_is_printed_without_a_long_search() -> None:
    text = "a" + " " * 200_000 + "b"
    started = time.perf_counter()
    assert plain_line(text) == text
    assert time.perf_counter() - started < 5
