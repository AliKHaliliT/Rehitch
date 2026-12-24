import re
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.adapters.harnesses.antigravity.brain_io import read_brain_artifacts

_ANY_ITEM = re.compile(r"^\s*[-*]\s+\[([ xX/-])\]\s+(.+?)\s*$")
_PIECES = st.sampled_from(["- [ ]", "* [x]", "\n- [/] ", "[", "]", "-", " ", "\t", "\n", "\u2003", "Ship", "it"])


def _checklist(home: Path, text: str) -> list[str]:
    brain = home / "brain" / "session-1"
    brain.mkdir(parents=True, exist_ok=True)
    (brain / "task.md").write_text(text, encoding="utf-8", newline="")
    return [item.content for artifact in read_brain_artifacts(home, "session-1") for item in artifact.todo_items]


@settings(derandomize=True, database=None, max_examples=200)
@given(st.lists(_PIECES, max_size=10).map("".join))
def test_property_a_checklist_item_is_the_rest_of_its_line(text: str) -> None:
    items = [found[2].strip() for line in text.strip().splitlines() if (found := _ANY_ITEM.match(line))]
    with TemporaryDirectory() as home:
        assert _checklist(Path(home), text) == items


def test_checklist_item_with_a_long_gap_in_it_is_read_without_a_long_search(tmp_path: Path) -> None:
    item = "a" + " " * 200_000 + "b"
    started = time.perf_counter()
    assert _checklist(tmp_path, f"- [ ] {item}") == [item]
    assert time.perf_counter() - started < 5
