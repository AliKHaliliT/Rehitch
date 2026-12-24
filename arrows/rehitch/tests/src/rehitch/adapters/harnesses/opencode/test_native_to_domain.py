import re
import time

from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.adapters.harnesses.opencode.native_to_domain import parse_opencode_bundle
from rehitch.domain.schemas.events import CompactionEvent

_ANY_ARCHIVE_LINE = re.compile(r"(?:^|\n)(?:Full transcript archive|Archive):\s*(.+?)\s*(?:\n|$)")
_PIECES = st.sampled_from(["Archive:", "\nArchive:", "Full transcript archive:", "\n", "\r", " ", "\t", "\u2003", "/a", "b"])


def _archive_path(summary: str) -> str | None:
    bundle = {"info": {"id": "ses_1"}, "messages": [{"type": "compaction", "summary": summary}]}
    compaction = parse_opencode_bundle(bundle, "ses_1.json", "0" * 64).events[0]
    assert isinstance(compaction, CompactionEvent)
    return compaction.archive_path


@settings(derandomize=True, database=None, max_examples=600)
@given(st.lists(_PIECES, max_size=9).map("".join))
def test_property_the_archive_path_is_the_rest_of_its_line(summary: str) -> None:
    found = _ANY_ARCHIVE_LINE.search(summary)
    assert _archive_path(summary) == (found[1].strip() if found else None)


def test_archive_path_with_a_long_gap_in_it_is_read_without_a_long_search() -> None:
    path = "a" + " " * 200_000 + "b"
    started = time.perf_counter()
    assert _archive_path(f"Archive: {path}") == path
    assert time.perf_counter() - started < 5
