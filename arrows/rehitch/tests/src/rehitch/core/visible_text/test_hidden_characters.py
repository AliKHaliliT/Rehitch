import sys

from rehitch.core.visible_text import show_hidden_characters

HIDING = {*range(0x20), *range(0x7F, 0xA0), *range(0x202A, 0x202F), *range(0x2066, 0x206A)} - {0x09, 0x0A}


def test_every_character_that_hides_or_steers_is_shown_and_no_other_one_changes() -> None:
    every = map(chr, range(sys.maxunicode + 1))
    assert {ord(char) for char in every if show_hidden_characters(char) != char} == HIDING


def test_hidden_character_becomes_the_escape_that_names_it() -> None:
    assert show_hidden_characters("a\x1b[2Jb\tc\nd\u202ee\x00") == "a\\x1b[2Jb\tc\nd\\u202ee\\x00"
