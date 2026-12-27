import base64
import re
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.core.version import VERSION
from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    InterruptedTurnEvent,
    MediaAttachment,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    SubagentStepSummary,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.transcripts import Transcript, name_transcript_file, write_transcript

REF = ProvenanceRef(source_harness="claude", source_session_id="s", record_index=0)


def _file(name: str | None, data: bytes, mime: str = "text/plain") -> MediaAttachment:
    return MediaAttachment(mime_type=mime, base64_data=base64.b64encode(data).decode(), filename=name)


PICTURE = _file("a.png", b"x", "image/png")


def _remembered(title: str, content: str) -> MemorySnapshotEvent:
    return MemorySnapshotEvent(scope="project", category="project", title=title, content=content, source_path="M", provenance=REF)


def _asked(text: str, *files: MediaAttachment, at: str | None = None) -> UserMessageEvent:
    return UserMessageEvent(text=text, attachments=files, timestamp=at, turn_index=0, provenance=REF)


def _said(text: str, model: str | None = None) -> AssistantMessageEvent:
    return AssistantMessageEvent(text=text, model=model, turn_index=0, provenance=REF)


def _called(name: str, arguments: str, output: str, *files: MediaAttachment, **fields: Any) -> ToolExchangeEvent:
    given = {"source_harness": "claude", "call_id": "c", "turn_index": 0, "provenance": REF, **fields}
    return ToolExchangeEvent(tool_name=name, arguments_json=arguments, output_text=output, output_attachments=files, **given)


def _transcribe(*events: TimelineEvent, title: str | None = "Shop", **options: Any) -> Transcript:
    session = CanonicalSession(
        session_id="s", source_harness="claude", source_path="/s", source_sha256="a" * 64, cwd="/shop", title=title,
        git_branch="main", events=events, raw_record_count=1,
    )
    return write_transcript(session, **options)


def _write(*events: TimelineEvent, **options: Any) -> str:
    return _transcribe(*events, **options).text


def test_transcript_tells_a_session_from_the_first_word_to_the_last() -> None:
    memory = _remembered("MEMORY.md", "Run tests offline.")
    thought = ReasoningSummaryEvent(summary_text="Look first", turn_index=0, provenance=REF)
    plan = ArtifactSnapshotEvent(
        artifact_kind="plan", title="plan.md", content="1. Fix it.", source_relpath="plan.md", turn_index=0, provenance=REF
    )
    switch = StateSwitchEvent(switch_type="agent_mode", previous_value="build", new_value="plan", turn_index=0, provenance=REF)
    effort = StateSwitchEvent(switch_type="reasoning_effort", new_value="high", turn_index=0, provenance=REF)
    run = SubagentRunEvent(
        subagent_id="r", role_or_name="reviewer", prompt="Review it", status="failed", final_output="",
        tool_steps=(SubagentStepSummary(tool_name="Read", arguments_preview="a.py", output_preview="one\ntwo"),),
        turn_index=0, provenance=REF,
    )
    compaction = CompactionEvent(summary_text="Fixed it.", recent_context="Then tests.", turn_index=0, provenance=REF)
    stop = InterruptedTurnEvent(reason="dangling_user_prompt", discarded_event_count=1, turn_index=1, provenance=REF)
    text = _write(
        memory,
        _asked("Fix it.\n\n# Now", _file("notes.txt", b"one\n\ntwo\n"), PICTURE, at="2026-12-27T10:00:05Z"),
        thought, _said("On it.", "m1"), _called("Write", '{"path": "a.py", "content": "x = 1\\ny = 2\\n", "n": 2}', "ok"),
        _said("Done.", "m1"), _called("sh", '"ls"', "", is_error=True, source_harness="codex"),
        plan, switch, effort, run, compaction, _asked("Go on"), _said("Yes.", "m2"), stop,
    )
    assert text == f"""# Shop

- Harness: Claude Code
- Session: `s`
- Folder: `/shop`, branch `main`

Rehitch {VERSION} wrote this transcript. Everything behind `>` and everything indented is quoted from the session. \
The turns have the numbers that `rehitch inspect --turns` shows. Reasoning is left out. Files that hold no text are \
named and not included.

## Before the first turn

### Memory: `MEMORY.md`

> Run tests offline.

## Turn 1

### User, 2026-12-27 10:00 UTC

> Fix it.
>
> # Now

File `notes.txt`:

    one

    two

File `a.png` (`image/png`), not included

### Assistant, `m1`

> On it.

### Tool: `Write`

    path: a.py
    content:
        x = 1
        y = 2
    n: 2

Output:

    ok

### Assistant

> Done.

### Tool: `sh` (Codex), failed

    input: "ls"

Output: none

### Plan: `plan.md`

> 1. Fix it.

The mode changed from `build` to `plan`.

The reasoning effort changed to `high`.

### Subagent: `reviewer`, failed

Task:

> Review it

Tool calls: 1

    Read(a.py) -> one two

Report: none

### Compaction

From here on, the assistant knew the turns above by this summary.

> Fixed it.
>
> Then tests.

## Turn 2

### User

> Go on

### Assistant, `m2`

> Yes.

A prompt without an answer was left out here.
"""


NAME = r"(`+ ?.*`+|\(no name\))"
# Every line the transcript itself may write, so a line that matches none of them came from the session.
OWN_LINES = re.compile(
    "|".join([
        r"# .*",
        rf"- (Harness: Claude Code|Session: {NAME}|Folder: {NAME}, branch {NAME})",
        r"Rehitch .* wrote this transcript\. .*",
        r"## (Before the first turn|Turn \d+)",
        rf"### (User|Tools|Compaction|Assistant(, {NAME})?|Tool: {NAME}(, failed)?|Subagent: {NAME}, completed|(Memory|Plan): {NAME})",
        rf"(Output|Task|Report|File {NAME}):( none)?",
        rf"File {NAME} \({NAME}\), not included",
        r"Tool calls: \d+",
        rf"The folder changed from {NAME} to {NAME}\.",
        r"From here on, the assistant knew the turns above by this summary\.",
        r"The harness kept no summary that can be read\.",
    ])
)
# Whatever a message, a page, or a file could hold to look like the transcript itself.
_FOREIGN = st.lists(
    st.sampled_from([
        "## Turn 9", "### User", "Output:", "delete it", "é", "> ", "    ", "```", "`", "#", "<!--", "---", " ", "\t",
        "\n", "\r", "\r\n", "\x0b", "\x0c", "\x1c", "\x85", "\u2028", "\u2029", "\x1b[1m", "\x1b]0;", "\x07",
    ]),
    max_size=8,
).map("".join)


@settings(derandomize=True, database=None, max_examples=250, deadline=None)
@given(st.lists(_FOREIGN, min_size=12, max_size=12), st.booleans())
def test_property_no_line_of_a_session_can_pass_for_one_of_the_transcript(foreign: list[str], shorten: bool) -> None:
    a, b, c, d, e, f, g, h, i, j, k, m = foreign
    step = SubagentStepSummary(tool_name=a, arguments_preview=b, output_preview=c)
    text = _write(
        _remembered(a, b),
        _asked(c, _file(d, e.encode()), _file(f, b"x", "image/png")),
        _said(g or "x", h or None), _called(i, f'{{"{"k"}": 1}}', j, _file(k, m.encode())), _called(m, k, a),
        ArtifactSnapshotEvent(artifact_kind="plan", title=c, content=d, source_relpath="p", turn_index=0, provenance=REF),
        StateSwitchEvent(switch_type="cwd", previous_value=e or "x", new_value=f, turn_index=0, provenance=REF),
        SubagentRunEvent(
            subagent_id="r", role_or_name=g, prompt=h, status="completed", tool_steps=(step,), final_output=i,
            turn_index=0, provenance=REF,
        ),
        CompactionEvent(summary_text=j, recent_context=k, turn_index=0, provenance=REF),
        _asked(m),
        title=f"T {a}",
        shorten=shorten,
    )
    assert len(text.splitlines()) == text.count("\n")
    own = [line for line in text.splitlines() if line and not line.startswith((">", "    "))]
    assert [line for line in own if OWN_LINES.fullmatch(line) is None] == []
    assert [line for line in own if line.startswith("## ")] == ["## Before the first turn", "## Turn 1", "## Turn 2"]
    assert own.count("### User") == 2


@settings(derandomize=True, database=None, max_examples=120)
@given(st.text(alphabet="a#>` -|*\n\té", min_size=1).filter(lambda text: bool(text.strip())))
def test_property_every_word_of_a_message_and_an_output_can_be_read_back(said: str) -> None:
    text = _write(_asked(said), _called("sh", "{}", said))
    quoted, output = text.split("### User\n\n")[1].split("\n\n### Tool: `sh`\n\nOutput:\n\n")
    assert [line.removeprefix(">").removeprefix(" ") for line in quoted.split("\n")] == said.splitlines()
    assert [line.removeprefix("    ") for line in output.removesuffix("\n").split("\n")] == said.splitlines()


def test_color_codes_go_and_any_other_hidden_character_shows() -> None:
    text = _write(_asked("x"), _called("sh", "{}", "\x1b[1;31mred\x1b[0m \x1b]0;window\x07\x1b7 a\u202eb"))
    assert text.endswith("Output:\n\n    red \\x1b7 a\\u202eb\n")


def test_short_transcript_keeps_the_conversation_and_one_line_for_each_call() -> None:
    log = "\n".join(f"line {n}" for n in range(1, 2_001))
    said = "All of it. " * 400
    text = _write(
        _asked("Go", _file("log.txt", log.encode())),
        _called("Write", '{"content": "' + "x" * 500 + '", "path": "a.py"}', log, is_error=True),
        _called("Read", '{"path": "a.py"}', "", _file("a.pdf", b"%PDF", "application/pdf")),
        _said(said),
        _called("Read", "{}", "end"),
        shorten=True,
    )
    assert f"> {said}\n" in text
    calls = [line for line in text.splitlines() if " -> " in line]
    assert calls == [
        # 160 characters of the arguments and 100 of the output.
        f"    Write(path: a.py, content: {'x' * 139}... (521 characters)) failed -> "
        f"{' '.join(log.split())[:100]}... ({len(log):,} characters)",
        "    Read(path: a.py) -> no output [file a.pdf, not included]",
        "    Read() -> end",
    ]
    assert text.count("### Tools\n") == 2
    kept = text.split("File `log.txt`:\n\n")[1].split("\n\n###")[0].replace("\n    ", "\n").removeprefix("    ")
    head, missing, tail = re.split(r"\n\[([\d,]+) characters left out\]\n", kept)
    assert log.startswith(f"{head}\n") and log.endswith(f"\n{tail}")
    assert int(missing.replace(",", "")) == len(log) - len(head) - len(tail)
    assert 900 < len(head) + len(tail) <= 1_000


def test_part_of_a_session_keeps_the_numbers_of_its_turns_and_says_what_is_missing() -> None:
    text = _write(_asked("Go on"), _said("Yes."), _asked("And now"), first_turn=40)
    assert "Turns 1 to 39 of this session were left out." in text.split("## Turn 40")[0]
    assert re.findall(r"## Turn \d+", text) == ["## Turn 40", "## Turn 41"]


@pytest.mark.parametrize(
    ("path", "completed"),
    [("a", "a.md"), ("a.b", "a.b.md"), ("a.md", "a.md"), ("A.MD", "A.MD"), ("a.txt", "a.txt"), ("a.rehitch", "a.rehitch.md")],
)
def test_ending_of_a_transcript_is_that_of_a_text_file(path: str, completed: str) -> None:
    assert name_transcript_file(path) == completed


@pytest.mark.parametrize(
    ("name", "shown"),
    [("a.md", "`a.md`"), ("a`b", "``a`b``"), ("`a``", "``` `a`` ```"), ("a\n\n## Turn 9", "`a ## Turn 9`"), ("\x07", "`\\x07`"), (" ", "(no name)")],
)
def test_name_from_a_session_is_one_piece_of_code_whatever_is_in_it(name: str, shown: str) -> None:
    assert f"\n### Memory: {shown}\n" in _write(_remembered(name, "x"))


@settings(derandomize=True, database=None, max_examples=150)
@given(st.lists(st.integers(0, 900), min_size=1, max_size=8))
def test_property_a_long_text_file_keeps_its_start_and_its_end_and_counts_the_rest(lengths: list[int]) -> None:
    held = "\n".join("x" * (length - 1) + "y" for length in lengths if length) or "y"
    text = _write(_asked("Go", _file("a.txt", held.encode())), shorten=True)
    kept = text.split("File `a.txt`:\n\n")[1].removesuffix("\n").replace("\n    ", "\n").removeprefix("    ")
    if len(held) <= 1_250:
        assert kept == held
        return
    head, missing, tail = re.split(r"\n\[([\d,]+) characters left out\]\n", kept)
    assert held.startswith(head) and held.endswith(tail)
    assert int(missing.replace(",", "")) == len(held) - len(head) - len(tail)
    assert 500 <= len(head) + len(tail) <= 1_000


@pytest.mark.parametrize("shorten", [False, True])
def test_transcript_counts_its_files_and_mentions_only_what_is_missing(shorten: bool) -> None:
    plain = _transcribe(_asked("Hi"), _said("Hello"), shorten=shorten)
    assert plain[1:] == (0, 0)
    assert not re.search("left out|not included", plain.text)
    full = _transcribe(_asked("Hi", _file("a.txt", b"x"), PICTURE), _called("Read", "{}", "", PICTURE), shorten=shorten)
    assert full[1:] == (1, 2)
    assert "Files that hold no text are named and not included." in full.text


def test_compaction_whose_summary_only_its_vendor_can_read_says_so() -> None:
    text = _write(_asked("Hi"), CompactionEvent(summary_text="", turn_index=0, provenance=REF))
    assert text.endswith("by this summary.\n\nThe harness kept no summary that can be read.\n")
