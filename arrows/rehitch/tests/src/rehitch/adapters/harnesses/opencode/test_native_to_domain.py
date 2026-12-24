import re
import time
from collections.abc import Callable

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.adapters.harnesses.opencode.native_to_domain import parse_opencode_bundle
from rehitch.domain.schemas.events import CompactionEvent, SubagentRunEvent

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


type Record = dict[str, object]

DONE: Record = {"time": {"created": 1, "completed": 2}}
RUNNING: Record = {"time": {"created": 1}}


def _v2(**fields: object) -> Record:
    return {"type": "assistant", "content": [{"type": "text", "text": "Two of five."}], **fields}


def _legacy(**fields: object) -> Record:
    return {"info": {"role": "assistant", **fields}, "parts": [{"type": "text", "text": "Two of five."}]}


def _status(answers: list[Record]) -> str:
    prompt: Record = {"type": "user", "text": "Inspect."}
    child: Record = {"info": {"id": "ses_child"}, "messages": [prompt, *answers, {"type": "agent-switched"}]}
    parent: Record = {"info": {"id": "ses_parent"}, "messages": []}
    (run,) = parse_opencode_bundle(parent, "parent.json", "0" * 64, [("ses_child", child)]).events
    assert isinstance(run, SubagentRunEvent)
    return run.status


@pytest.mark.parametrize("make", [_v2, _legacy])
def test_opencode_child_status_follows_the_marks_of_its_last_answer(make: Callable[..., Record]) -> None:
    assert _status([make(**DONE)]) == "completed"
    assert _status([make()]) == "completed"
    assert _status([make(**RUNNING)]) == "interrupted"
    assert _status([make(**RUNNING), make(**DONE)]) == "completed"
    assert _status([make(**DONE, error={"name": "APIError"})]) == "failed"
    assert _status([make(**DONE, error={"name": "MessageAbortedError"})]) == "interrupted"
    assert _status([make(**DONE, error={"type": "aborted"})]) == "interrupted"
    assert _status([make(**DONE, error={"name": "APIError"}), make(**DONE)]) == "completed"


def test_opencode_child_with_a_failed_command_and_no_answer_still_reads_as_failed() -> None:
    assert _status([{"type": "shell", "command": "pytest", "status": "killed"}]) == "failed"
