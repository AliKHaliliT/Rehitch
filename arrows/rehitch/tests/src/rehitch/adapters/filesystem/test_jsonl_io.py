import codecs
import json
import os
import tracemalloc
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.adapters.filesystem import (
    FileTransactionJournal,
    parse_jsonl_records,
    read_bounded_bytes,
    read_bounded_jsonl,
    write_jsonl_atomic,
)
from rehitch.domain.exceptions import CorruptSessionError

_TWO_LINES = b'{"n":1}\n{"n":2}\n'
_TWO_RECORDS = [{"n": 1}, {"n": 2}]


def test_jsonl_round_trip_and_bound_guards(tmp_path: Path) -> None:
    target = tmp_path / "rollout.jsonl"
    journal = FileTransactionJournal(tmp_path / "archives")
    write_jsonl_atomic(target, [{"type": "user", "n": 1}, {"type": "assistant", "n": 2}], journal)
    journal.commit()

    records, digest = read_bounded_jsonl(target)
    assert len(digest) == 64
    assert records == [{"type": "user", "n": 1}, {"type": "assistant", "n": 2}]

    with pytest.raises(CorruptSessionError):
        read_bounded_jsonl(target, max_records=1)

    with pytest.raises(CorruptSessionError):
        read_bounded_jsonl(target, max_record_bytes=5)

    bad_json = tmp_path / "bad.jsonl"
    bad_json.write_text('["not_a_dict"]\n', encoding="utf-8")
    with pytest.raises(CorruptSessionError):
        read_bounded_jsonl(bad_json)

    link_path = tmp_path / "sym.db"
    symlink_created = True
    try:
        link_path.symlink_to(target)
    except OSError:
        symlink_created = False
    if symlink_created:
        with pytest.raises(CorruptSessionError):
            read_bounded_bytes(link_path, reject_symlink=True)


@pytest.mark.parametrize(
    "tail",
    [
        pytest.param(b'{"text":"PRIVATE half a rec', id="mid-string"),
        pytest.param('{"text":"PRIVATE \u20ac'.encode()[:-1], id="inside-a-multibyte-character"),
        pytest.param(b'{"text":"PRIVATE", "n":' + b"7" * 5_000, id="inside-an-overlong-number"),
        pytest.param(b"\x00" * 64, id="nul-tail"),
        pytest.param(b'{"text":"PRIVATE' + b"\x00" * 64, id="record-ending-in-nul-bytes"),
    ],
)
def test_cut_off_final_line_is_dropped_and_logged_without_its_content(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    tail: bytes,
) -> None:
    path = tmp_path / "cut.jsonl"
    path.write_bytes(_TWO_LINES + tail)

    with caplog.at_level("WARNING", logger="rehitch.adapters.filesystem"):
        records, _ = read_bounded_jsonl(path)

    assert records == _TWO_RECORDS
    (warning,) = caplog.records
    assert str(path) in warning.getMessage()
    assert "line 3" in warning.getMessage()
    assert "PRIVATE" not in caplog.text


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param(_TWO_LINES, id="newline-at-the-end"),
        pytest.param(_TWO_LINES.removesuffix(b"\n"), id="complete-final-record-without-newline"),
        pytest.param(b'\n{"n":1}\n \n{"n":2}\n\t', id="blank-lines"),
        pytest.param(codecs.BOM_UTF8 + b'{"n":1}\r\n{"n":2}\r', id="byte-order-mark-and-crlf"),
    ],
)
def test_whole_transcript_keeps_its_final_record_and_logs_nothing(
    caplog: pytest.LogCaptureFixture,
    raw: bytes,
) -> None:
    with caplog.at_level("WARNING", logger="rehitch.adapters.filesystem"):
        assert parse_jsonl_records(raw, "whole transcript") == _TWO_RECORDS
    assert caplog.records == []


@pytest.mark.parametrize(
    ("raw", "bad_line"),
    [
        pytest.param(b'{"n":1}\n{"n":\n{"n":3}\n', 2, id="malformed-middle-line"),
        pytest.param(b'{"n":1}\n{"n":\n{"n":', 2, id="malformed-middle-line-above-a-cut-off-one"),
        pytest.param(_TWO_LINES + b'{"n":\n', 3, id="malformed-final-line-ending-in-newline"),
        pytest.param(_TWO_LINES + b'{"n":\r\n', 3, id="malformed-final-line-ending-in-crlf"),
        pytest.param(b'{"n":1}\n{"n":"\xff"}\n{"n":3}\n', 2, id="non-utf8-middle-line"),
        pytest.param(_TWO_LINES + b'{"n":"\xff"}\n', 3, id="non-utf8-final-line-ending-in-newline"),
        pytest.param(b'{"n":1}\n\x00\x00\n{"n":3}\n', 2, id="nul-bytes-on-a-middle-line"),
        pytest.param(b'{"n":1}\n{"n":' + b"7" * 5_000 + b"}\n", 2, id="overlong-number-on-a-middle-line"),
        pytest.param(_TWO_LINES + b'["n"]', 3, id="final-line-that-parses-but-is-no-object"),
    ],
)
def test_malformed_line_other_than_a_cut_off_final_one_refuses_the_transcript(
    raw: bytes,
    bad_line: int,
) -> None:
    with pytest.raises(CorruptSessionError, match=f"line {bad_line} in damaged transcript"):
        parse_jsonl_records(raw, "damaged transcript")


def test_limits_admit_a_transcript_at_each_bound_and_refuse_it_one_past(tmp_path: Path) -> None:
    path = tmp_path / "bounded.jsonl"
    raw = codecs.BOM_UTF8 + _TWO_LINES.replace(b"\n", b"\r\n")
    path.write_bytes(raw)

    at_bounds, _ = read_bounded_jsonl(
        path, max_source_bytes=len(raw), max_record_bytes=len(b'{"n":1}'), max_records=2
    )
    assert at_bounds == _TWO_RECORDS
    with pytest.raises(CorruptSessionError):
        read_bounded_jsonl(path, max_source_bytes=len(raw) - 1)
    with pytest.raises(CorruptSessionError):
        read_bounded_jsonl(path, max_record_bytes=len(b'{"n":1}') - 1)
    with pytest.raises(CorruptSessionError):
        read_bounded_jsonl(path, max_records=1)


class _FileMeasuredEarly(type(Path())):  # type: ignore[misc]
    def stat(self, *, follow_symlinks: bool = True) -> os.stat_result:
        now = super().stat(follow_symlinks=follow_symlinks)
        return os.stat_result((*now[:6], 3, *now[7:10]))


def test_file_that_grew_since_it_was_measured_is_read_whole_up_to_the_limit(tmp_path: Path) -> None:
    path = _FileMeasuredEarly(tmp_path / "growing.jsonl")
    path.write_bytes(b"0123456789")
    assert path.stat().st_size == 3
    assert read_bounded_bytes(path, max_source_bytes=10)[0] == b"0123456789"
    with pytest.raises(CorruptSessionError, match="grew beyond"):
        read_bounded_bytes(path, max_source_bytes=9)


def test_small_file_is_read_without_reserving_the_whole_limit(tmp_path: Path) -> None:
    path = tmp_path / "small.md"
    path.write_bytes(b"note")
    tracemalloc.start()
    try:
        read_bounded_bytes(path, max_source_bytes=268_435_456)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 1_000_000


def test_cut_off_final_line_is_no_record_but_still_obeys_the_byte_limits(tmp_path: Path) -> None:
    path = tmp_path / "cut.jsonl"
    path.write_bytes(_TWO_LINES + b'{"text":"half a rec')

    records, _ = read_bounded_jsonl(path, max_records=2)
    assert records == _TWO_RECORDS
    with pytest.raises(CorruptSessionError, match="line 3"):
        read_bounded_jsonl(path, max_record_bytes=len(b'{"n":1}'))
    with pytest.raises(CorruptSessionError):
        read_bounded_jsonl(path, max_source_bytes=len(_TWO_LINES))


@settings(derandomize=True, database=None, max_examples=100)
@given(
    records=st.lists(
        st.dictionaries(
            st.text(max_size=6),
            st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=12)),
            max_size=3,
        ),
        min_size=1,
        max_size=3,
    ),
    newline=st.sampled_from([b"\n", b"\r\n"]),
    byte_order_mark=st.sampled_from([b"", codecs.BOM_UTF8]),
)
def test_property_transcript_cut_at_any_byte_keeps_exactly_its_complete_records(
    records: list[dict[str, object]],
    newline: bytes,
    byte_order_mark: bytes,
) -> None:
    raw = byte_order_mark
    spans: list[tuple[int, int]] = []
    for record in records:
        start = len(raw)
        raw += json.dumps(record, ensure_ascii=False).encode("utf-8")
        spans.append((start, len(raw)))
        raw += newline

    for cut in range(len(raw) + 1):
        complete = [record for record, (_, end) in zip(records, spans, strict=True) if end <= cut]
        assert parse_jsonl_records(raw[:cut], "cut transcript") == complete
        if any(start < cut < end for start, end in spans):
            with pytest.raises(CorruptSessionError):
                parse_jsonl_records(raw[:cut] + newline, "cut transcript")
