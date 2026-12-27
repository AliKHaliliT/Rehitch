import json
import re
from collections.abc import Sequence
from typing import NamedTuple

from rehitch.core.json_text import load_json
from rehitch.core.version import VERSION
from rehitch.core.visible_text import show_hidden_characters
from rehitch.domain.schemas.artifacts import ArtifactKind, ArtifactSnapshotEvent
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    InterruptedTurnEvent,
    MediaAttachment,
    ReasoningSummaryEvent,
    StateSwitchEvent,
    SubagentRunEvent,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.memories import MemorySnapshotEvent
from rehitch.domain.schemas.provenance import HARNESS_NAMES
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.formatting import choose_title, read_timestamp
from rehitch.services.normalization import describe_left_out_turns, read_text_file

_ENDINGS = (".md", ".markdown", ".txt")
# What a program prints to color its output or to name a window. Each part ends at the next escape at the latest.
_COLOR_CODE_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\))")
# Characters that a shortened transcript keeps of the arguments of a call, of its output, and of an attached text file.
_ROOM_FOR_ARGUMENTS = 160
_ROOM_FOR_OUTPUT = 100
_ROOM_FOR_FILE = 1_000
_PLAN_NAMES: dict[ArtifactKind, str] = {
    "plan": "Plan",
    "todo_list": "Task list",
    "task_checklist": "Task list",
    "walkthrough": "Walkthrough",
    "other": "Document",
}
_SWITCH_NAMES = {"model": "model", "reasoning_effort": "reasoning effort", "agent_mode": "mode", "cwd": "folder"}
_CUT_SHORT = {
    "incomplete_tool_call": "A tool call without a result was left out here.",
    "dangling_user_prompt": "A prompt without an answer was left out here.",
    "streaming_cutoff": "An answer that broke off was left out here.",
    "excluded_rehitch_turn": "The turn that started this export was left out here.",
}


class Transcript(NamedTuple):

    """

    A session as text, with how many of its attached files stand in it and how many are only named.

    """

    text: str
    files_as_text: int
    files_left_out: int


def name_transcript_file(path: str) -> str:

    """

    Complete an output path with the ending of a Markdown file.


    Parameters
    ----------
    path : str
        Path the user gave.


    Returns
    -------
    completed : str
        The same path, with `.md` added unless it ends like a text file already.


    Raises
    ------
    None.

    """

    return path if path.lower().endswith(_ENDINGS) else f"{path}.md"


def _split_lines(text: str) -> list[str]:
    # Every kind of line break counts here, so that no line of a session starts without its mark.
    return [show_hidden_characters(line) for line in _COLOR_CODE_RE.sub("", text).splitlines()]


def _quote(text: str) -> str:
    return "\n".join(f"> {line}" if line else ">" for line in _split_lines(text))


def _indent(text: str) -> str:
    return "\n".join(f"    {line}" if line else "" for line in _split_lines(text))


def _name(text: str) -> str:
    line = show_hidden_characters(" ".join(text.split()))
    if not line:
        return "(no name)"
    ticks = "`" * (1 + max(map(len, re.findall("`+", line)), default=0))
    gap = " " if line.startswith("`") or line.endswith("`") else ""
    return f"{ticks}{gap}{line}{gap}{ticks}"


def _label(label: str, body: str) -> list[str]:
    return [f"{label}:", body] if body.strip() else [f"{label}: none"]


def _clip(text: str, room: int) -> str:
    line = " ".join(_COLOR_CODE_RE.sub("", text).split())
    return line if len(line) <= room else f"{line[:room]}... ({len(text):,} characters)"


def _cut_middle(text: str, room: int) -> str:
    # A little over the limit stays whole, since the note about a cut takes room as well.
    if len(text) <= room * 5 // 4:
        return text
    head, tail = text[: room * 3 // 4], text[-(room // 4) :]
    line_end, line_start = head.rfind("\n"), tail.find("\n")
    head = head[:line_end] if line_end >= len(head) // 2 else head
    tail = tail[line_start + 1 :] if 0 <= line_start <= len(tail) // 2 else tail
    return f"{head}\n[{len(text) - len(head) - len(tail):,} characters left out]\n{tail}"


def _read_arguments(raw: str) -> list[tuple[str, str]]:
    try:
        loaded = load_json(raw)
    except ValueError:
        loaded = raw
    if not isinstance(loaded, dict):
        return [("input", raw)] if raw.strip() else []
    return [(name, value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)) for name, value in loaded.items()]


def _list_arguments(raw: str) -> str:
    listed: list[str] = []
    for name, value in _read_arguments(raw):
        lines = value.splitlines()
        listed += [f"{name}: {lines[0]}"] if len(lines) == 1 else [f"{name}:", *(f"    {line}" for line in lines)]
    return "\n".join(listed)


def _summarize_call(event: ToolExchangeEvent) -> str:
    # The short arguments come first, because a path says more about a call than the start of a long text.
    arguments = sorted(_read_arguments(event.arguments_json), key=lambda argument: len(argument[1]))
    given = _clip(", ".join(f"{name}: {value}" for name, value in arguments), _ROOM_FOR_ARGUMENTS)
    files = "".join(f" [file {file.filename or file.mime_type}, not included]" for file in event.output_attachments)
    outcome = " failed" if event.is_error else ""
    return f"{event.tool_name}({given}){outcome} -> {_clip(event.output_text, _ROOM_FOR_OUTPUT) or 'no output'}{files}"


class _Writer:

    def __init__(self, session: CanonicalSession, first_turn: int, *, shorten: bool) -> None:
        self.blocks: list[str] = []
        self.files_as_text = 0
        self.files_left_out = 0
        self.leaves_reasoning_out = False
        self._harness = session.source_harness
        self._turn = first_turn - 1
        self._model: str | None = None
        self._shorten = shorten
        self._calls: list[str] = []

    def add(self, event: TimelineEvent) -> None:
        if isinstance(event, ReasoningSummaryEvent):
            self.leaves_reasoning_out |= bool(event.summary_text)
        elif isinstance(event, UserMessageEvent):
            self.finish_calls()
            self._add_prompt(event)
        else:
            if not self.blocks:
                self.blocks.append("## Before the first turn")
            self._add_within_turn(event)

    def _add_within_turn(self, event: TimelineEvent) -> None:
        if isinstance(event, ToolExchangeEvent):
            self._add_tool_call(event)
            return
        self.finish_calls()
        if isinstance(event, AssistantMessageEvent):
            self._add_answer(event)
        elif isinstance(event, SubagentRunEvent):
            self._add_subagent(event)
        elif isinstance(event, ArtifactSnapshotEvent):
            self.blocks += [f"### {_PLAN_NAMES[event.artifact_kind]}: {_name(event.title)}", _quote(event.content)]
        elif isinstance(event, MemorySnapshotEvent):
            self.blocks += [f"### Memory: {_name(event.title)}", _quote(event.content)]
        elif isinstance(event, CompactionEvent):
            self._add_compaction(event)
        elif isinstance(event, StateSwitchEvent):
            before = f" from {_name(event.previous_value)}" if event.previous_value else ""
            self.blocks.append(f"The {_SWITCH_NAMES[event.switch_type]} changed{before} to {_name(event.new_value)}.")
        elif isinstance(event, InterruptedTurnEvent):
            self.blocks.append(_CUT_SHORT[event.reason])

    def _add_prompt(self, event: UserMessageEvent) -> None:
        self._turn += 1
        moment = read_timestamp(event.timestamp)
        when = f", {moment:%Y-%m-%d %H:%M} UTC" if moment is not None else ""
        self.blocks += [f"## Turn {self._turn}", f"### User{when}", *([_quote(event.text)] if event.text.strip() else [])]
        self._add_files(event.attachments)

    def _add_answer(self, event: AssistantMessageEvent) -> None:
        if not event.text.strip():
            return
        is_new = event.model is not None and event.model != self._model
        self._model = event.model or self._model
        self.blocks += [f"### Assistant{f', {_name(event.model)}' if event.model and is_new else ''}", _quote(event.text)]

    def _add_tool_call(self, event: ToolExchangeEvent) -> None:
        if self._shorten:
            self._calls.append(" ".join(_summarize_call(event).split()))
            self.files_left_out += len(event.output_attachments)
            return
        origin = f" ({HARNESS_NAMES[event.source_harness]})" if event.source_harness != self._harness else ""
        self.blocks.append(f"### Tool: {_name(event.tool_name)}{origin}{', failed' if event.is_error else ''}")
        arguments = _indent(_list_arguments(event.arguments_json))
        self.blocks += [arguments] if arguments.strip() else []
        self.blocks += _label("Output", _indent(event.output_text))
        self._add_files(event.output_attachments)

    def finish_calls(self) -> None:
        if self._calls:
            self.blocks += ["### Tools", _indent("\n".join(self._calls))]
            self._calls = []

    def _add_files(self, files: Sequence[MediaAttachment]) -> None:
        for file in files:
            name = f"File {_name(file.filename or '')}"
            text = read_text_file(file)
            if text is None:
                self.files_left_out += 1
                self.blocks.append(f"{name} ({_name(file.mime_type)}), not included")
            else:
                self.files_as_text += 1
                self.blocks += _label(name, _indent(_cut_middle(text, _ROOM_FOR_FILE) if self._shorten else text))

    def _add_subagent(self, event: SubagentRunEvent) -> None:
        steps = [f"{step.tool_name}({step.arguments_preview}) -> {step.output_preview}" for step in event.tool_steps]
        listed = [] if self._shorten else [_indent("\n".join(" ".join(step.split()) for step in steps))]
        self.blocks += [
            f"### Subagent: {_name(event.role_or_name)}, {event.status}",
            *_label("Task", _quote(event.prompt)),
            *([f"Tool calls: {len(steps)}", *listed] if steps else []),
            *_label("Report", _quote(event.final_output)),
        ]

    def _add_compaction(self, event: CompactionEvent) -> None:
        summary = "\n\n".join(part for part in (event.summary_text, event.recent_context) if part)
        self.blocks += [
            "### Compaction",
            "From here on, the assistant knew the turns above by this summary.",
            *([_quote(summary)] if summary.strip() else ["The harness kept no summary that can be read."]),
        ]


def _write_header(session: CanonicalSession, writer: _Writer, first_turn: int, *, shorten: bool) -> list[str]:
    title = show_hidden_characters(" ".join(choose_title(session, session.source_harness).split()))
    branch = f", branch {_name(session.git_branch)}" if session.git_branch else ""
    facts = [f"- Harness: {HARNESS_NAMES[session.source_harness]}", f"- Session: {_name(session.session_id)}"]
    facts += [f"- Folder: {_name(session.cwd)}{branch}"] if session.cwd else []
    notes = [
        f"Rehitch {VERSION} wrote this transcript. Everything behind `>` and everything indented is quoted from the "
        "session. The turns have the numbers that `rehitch inspect --turns` shows."
    ]
    notes += [describe_left_out_turns(first_turn)] if first_turn > 1 else []
    notes += ["Reasoning is left out."] if writer.leaves_reasoning_out else []
    notes += ["Files that hold no text are named and not included."] if writer.files_left_out else []
    notes += ["Each tool call is one line, and a long text file is cut in the middle."] if shorten else []
    return [f"# {title}", "\n".join(facts), " ".join(notes)]


def write_transcript(session: CanonicalSession, *, first_turn: int = 1, shorten: bool = False) -> Transcript:

    """

    Write a session as Markdown that a person or an assistant can read from top to bottom.

    Every line that comes from the session starts with `>` or with four spaces, so nothing a message or a tool
    printed can pass for a heading, and so for a word of somebody else.


    Parameters
    ----------
    session : CanonicalSession
        Session in the neutral form.
    first_turn : int
        Number of the first turn, which is not one when the session is a part of a longer one.
    shorten : bool
        Whether to write one line for each tool call, and to keep only the start and the end of a long text file.


    Returns
    -------
    transcript : Transcript
        The text, and what became of the attached files.


    Raises
    ------
    None.

    """

    writer = _Writer(session, first_turn, shorten=shorten)
    for event in session.events:
        writer.add(event)
    writer.finish_calls()
    blocks = [*_write_header(session, writer, first_turn, shorten=shorten), *writer.blocks]
    return Transcript("\n\n".join(blocks) + "\n", writer.files_as_text, writer.files_left_out)
