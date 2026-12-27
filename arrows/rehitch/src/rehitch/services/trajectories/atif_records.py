import base64
import binascii
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from hashlib import sha256
from typing import NamedTuple

from rehitch.core.json_text import load_json
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    CompactionEvent,
    MediaAttachment,
    ReasoningSummaryEvent,
    SubagentRunEvent,
    SubagentStepSummary,
    TimelineEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import CanonicalSession

ATIF_VERSION = "ATIF-v2.0"
# ATIF names whoever defines extra data by a domain or a web address.
REHITCH_NAMESPACE = "https://github.com/AliKHaliliT/Rehitch"
_AGENT_NAMES: dict[HarnessId, str] = {
    "claude": "claude-code",
    "codex": "codex-cli",
    "antigravity": "antigravity-cli",
    "opencode": "opencode",
}
_RUN_STATUS = {"completed": "completed", "failed": "failed", "killed": "cancelled", "interrupted": "cancelled"}
_MEDIA_TYPES = ("image", "audio", "video")

type Record = dict[str, object]


class AtifDocument(NamedTuple):

    """

    One session as the records of an ATIF document, with its attached files by SHA-256 digest.

    """

    records: list[Record]
    blobs: dict[str, bytes]


def _parse_time(raw: str | None) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(raw) if raw else None
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed is not None and parsed.tzinfo is None else parsed


def _write_time(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _without_gaps(**fields: object) -> Record:
    # ATIF reads a field that is left out as unknown, and an empty one as known to be empty.
    return {name: value for name, value in fields.items() if value is not None and value not in ("", [], {})}


def _model(name: str | None, provider: str | None = None, effort: str | None = None) -> Record:
    return _without_gaps(name=name, provider=provider, reasoning_effort=effort)


def _parse_arguments(raw: str) -> Record:
    try:
        loaded = load_json(raw)
        json.dumps(loaded, allow_nan=False)
    except ValueError:
        return {"input": raw}
    return loaded if isinstance(loaded, dict) else {"input": loaded}


class _Trajectory:

    def __init__(self, trajectory_id: str, model: str | None, effort: str | None = None) -> None:
        self.trajectory_id = trajectory_id
        self.steps: list[Record] = []
        self._model = (model, effort)
        self._times: list[datetime] = []
        self._open: Record | None = None
        self._last_output: datetime | None = None
        self._action_ids: set[str] = set()

    def _touch(self, step: Record, *moments: datetime | None) -> None:
        for moment in moments:
            if moment is None:
                continue
            self._times.append(moment)
            step.setdefault("start_time", _write_time(moment))
            step["end_time"] = max(str(step.get("end_time", "")), _write_time(moment))

    def add_step(self, source: str, timestamp: str | None, **fields: object) -> Record:
        self._open = None
        step: Record = {"step_id": len(self.steps) + 1, "source": source}
        self._touch(step, _parse_time(timestamp))
        step.update(_without_gaps(**fields))
        self.steps.append(step)
        return step

    def _agent_step(self, timestamp: str | None, *, is_call: bool = False) -> Record:
        # A step is one answer of the model. What it says after a result is the next one, and so is a call it
        # makes after a result came in, while calls that overlap were made together.
        step = self._open
        if step is not None and "actions" in step:
            began = _parse_time(timestamp)
            follows = began is not None and self._last_output is not None and began > self._last_output
            step = step if is_call and not follows else None
        if step is None:
            step = self.add_step("agent", timestamp, content=None)
            step["content"] = []
            self._open = step
            self._last_output = None
        self._touch(step, _parse_time(timestamp))
        return step

    def _append(self, step: Record, name: str, item: Record) -> None:
        items = step.setdefault(name, [])
        if isinstance(items, list):
            items.append(item)

    def add_part(self, timestamp: str | None, part: Record, model: Record) -> None:
        step = self._agent_step(timestamp)
        self._append(step, "content", part)
        if model.get("name") and (model.get("name"), model.get("reasoning_effort") or self._model[1]) != self._model:
            step["model"] = model

    def add_action(self, event: ToolExchangeEvent, output: list[Record]) -> None:
        step = self._agent_step(event.timestamp, is_call=True)
        finished = _parse_time(event.completed_at)
        times = [moment for moment in (self._last_output, finished) if moment is not None]
        self._last_output = max(times) if times else None
        self._touch(step, finished)
        self._add_call(
            step,
            event.call_id,
            type="tool",
            name=event.tool_name,
            arguments=_parse_arguments(event.arguments_json),
            output=output,
            errored=event.is_error or None,
            start_time=self._stamp(event.timestamp),
            end_time=self._stamp(event.completed_at),
        )

    def add_summarized_call(self, number: int, call: SubagentStepSummary) -> None:
        cut: Record = {"truncation": {"strategy": "head"}}
        self._add_call(
            self._agent_step(None, is_call=True),
            f"{self.trajectory_id}-call-{number}",
            type="tool",
            name=call.tool_name,
            arguments=_without_gaps(preview=call.arguments_preview),
            output=[{"type": "text", "text": call.output_preview}] if call.output_preview else None,
            errored=call.is_error or None,
            modified_fields={"arguments": cut, "output": cut},
        )

    def _add_call(self, step: Record, call_id: str, **fields: object) -> None:
        action_id, copy = call_id or "call", 2
        while action_id in self._action_ids:
            action_id, copy = f"{call_id or 'call'}#{copy}", copy + 1
        self._action_ids.add(action_id)
        self._append(step, "content", {"type": "action", "action_id": action_id})
        self._append(step, "actions", {"action_id": action_id, **_without_gaps(**fields)})

    @staticmethod
    def _stamp(raw: str | None) -> str | None:
        moment = _parse_time(raw)
        return _write_time(moment) if moment is not None else None

    def describe(self, **fields: object) -> Record:
        first, last = (min(self._times), max(self._times)) if self._times else (None, None)
        spoken = [step for step in self.steps if step["source"] == "agent" and self._says_something(step)]
        metrics: Record = {"total_steps": len(self.steps), "total_llm_calls": len(spoken)}
        if first is not None and last is not None:
            metrics["total_duration_ms"] = round((last - first).total_seconds() * 1000)
        header = _without_gaps(
            start_time=_write_time(first) if first is not None else None,
            end_time=_write_time(last) if last is not None else None,
            first_step_id=1 if self.steps else None,
            **fields,
        )
        return {**header, "step_count": len(self.steps), "final_metrics": metrics}

    @staticmethod
    def _says_something(step: Record) -> bool:
        content = step.get("content")
        return isinstance(content, list) and any(part.get("type") != "action" for part in content)


class _Builder:

    def __init__(self, session: CanonicalSession, *, with_files: bool) -> None:
        self.session = session
        self.root = _Trajectory(session.session_id, session.primary_model, session.reasoning_effort)
        self.children: list[tuple[_Trajectory, Record]] = []
        self.extras: list[Record] = []
        self.blobs: dict[str, bytes] = {}
        self._with_files = with_files
        self._ids = {session.session_id}

    def _file_part(self, file: MediaAttachment) -> Record:
        try:
            data = base64.b64decode(file.base64_data, validate=True)
        except binascii.Error:
            return {"type": "text", "text": f"[file that cannot be read: {file.filename or file.mime_type}]"}
        digest = sha256(data).hexdigest()
        self.blobs[digest] = data
        source = _without_gaps(
            digest=f"urn:sha256:{digest}",
            uri=f"blobs/sha256/{digest[:2]}/{digest}" if self._with_files else None,
            media_type=file.mime_type,
            filename=file.filename,
        )
        family = file.mime_type.partition("/")[0]
        return {"type": family if family in _MEDIA_TYPES else "document", "source": {**source, "size_bytes": len(data)}}

    def _parts(self, text: str, files: Sequence[MediaAttachment]) -> list[Record]:
        said: list[Record] = [{"type": "text", "text": text}] if text else []
        return said + [self._file_part(file) for file in files]

    def add(self, event: TimelineEvent) -> None:
        if isinstance(event, UserMessageEvent):
            self.root.add_step("user", event.timestamp, content=self._parts(event.text, event.attachments))
        elif isinstance(event, AssistantMessageEvent):
            if event.text:
                model = _model(event.model, event.provider, event.reasoning_effort)
                self.root.add_part(event.timestamp, {"type": "text", "text": event.text}, model)
        elif isinstance(event, ReasoningSummaryEvent):
            if event.summary_text:
                thought: Record = {"text": event.summary_text}
                if event.provenance.source_harness == "codex":
                    thought["summarized"] = True
                self.root.add_part(event.timestamp, {"type": "reasoning", "reasoning": thought}, _model(event.model))
        elif isinstance(event, ToolExchangeEvent):
            self.root.add_action(event, self._parts(event.output_text, event.output_attachments))
        elif isinstance(event, SubagentRunEvent):
            self._add_child(event)
        elif isinstance(event, CompactionEvent):
            self._add_compaction(event)
        else:
            # ATIF has no place of its own for a plan, a memory, or a switch of the mode.
            fields = event.model_dump(mode="json", exclude={"provenance", "turn_index"}, exclude_none=True)
            self.extras.append({**_without_gaps(after_step_id=len(self.root.steps) or None), **fields})

    def _add_compaction(self, event: CompactionEvent) -> None:
        last = len(self.root.steps)
        summary = "\n\n".join(part for part in (event.summary_text, event.recent_context) if part)
        fields = _without_gaps(summary=summary, step_id_start=1 if last else None, step_id_end=last or None)
        compaction = {"trigger": "limit" if event.auto else "manual", "boundary": "replace", **fields}
        self.root.add_step("system", event.timestamp, compaction=compaction)

    def _add_child(self, event: SubagentRunEvent) -> None:
        child_id, copy = event.subagent_id or "subagent", 2
        while child_id in self._ids:
            child_id, copy = f"{event.subagent_id or 'subagent'}#{copy}", copy + 1
        self._ids.add(child_id)
        child = _Trajectory(child_id, event.model, event.reasoning_effort)
        if event.prompt:
            child.add_step("user", event.timestamp, content=[{"type": "text", "text": event.prompt}])
        for number, call in enumerate(event.tool_steps, start=1):
            child.add_summarized_call(number, call)
        if event.final_output:
            child.add_part(event.completed_at, {"type": "text", "text": event.final_output}, {})
        lineage: Record = {
            "parent_trajectory_id": self.root.trajectory_id,
            "parent_reason": "subagent",
            **_without_gaps(parent_step_id=len(self.root.steps) or None, title=event.role_or_name),
            "ancestor_trajectory_ids": [self.root.trajectory_id],
            "trajectory_depth": 1,
            "status": _RUN_STATUS[event.status],
            "agent": self._agent(_model(event.model, effort=event.reasoning_effort), role=event.role_or_name),
        }
        self.children.append((child, lineage))

    def _agent(self, model: Record, role: str | None = None) -> Record:
        name = _AGENT_NAMES[self.session.source_harness]
        return _without_gaps(name=name, version=self.session.cli_version, role=role, model=model)

    def finish(self, created: datetime) -> AtifDocument:
        session = self.session
        model = _model(session.primary_model, session.primary_provider, session.reasoning_effort)
        vcs = _without_gaps(system="git" if session.git_branch else None, branch=session.git_branch)
        place = _without_gaps(cwd=session.cwd, vcs=vcs)
        hops = [
            _without_gaps(harness=hop.source_harness, session_id=hop.source_session_id, moved_at=hop.transferred_at)
            for hop in session.origin_chain
        ]
        header: Record = {
            "ancestor_trajectory_ids": [],
            "trajectory_depth": 0,
            "agent": self._agent(model),
            **_without_gaps(
                child_trajectory_ids=[child.trajectory_id for child, _ in self.children],
                title=session.title,
                environments=[place] if place else None,
                extensions={REHITCH_NAMESPACE: {"moved_from": hops}} if hops else None,
            ),
        }
        described = [(tree, tree.describe(**fields)) for tree, fields in ((self.root, header), *self.children)]
        # `describe` leaves empty lists out, and a trajectory without ancestors has to say so.
        described[0][1]["ancestor_trajectory_ids"] = []
        envelope = {"session_id": session.session_id}
        previews: list[Record] = []
        body: list[Record] = []
        for tree, fields in described:
            place_of = {**envelope, "trajectory_id": tree.trajectory_id}
            short = {name: value for name, value in fields.items() if name not in {"environments", "extensions"}}
            previews.append({"type": "trajectory", **place_of, "trajectory": short})
            body.append({"type": "trajectory", **place_of, "trajectory": fields})
            body += [{"type": "step", **place_of, "step": step} for step in tree.steps]
        root = {**envelope, "trajectory_id": self.root.trajectory_id}
        body += [
            {"type": "extension", **root, "extension": {"namespace": REHITCH_NAMESPACE, "data": data}}
            for data in self.extras
        ]
        meta: Record = {
            "schema_version": ATIF_VERSION,
            "document_type": "trajectories",
            "create_time": _write_time(created),
            "manifest": {"trajectories": previews},
        }
        return AtifDocument([{"type": "meta", "meta": meta}, *body], self.blobs)


def build_atif_document(session: CanonicalSession, created: datetime, *, with_files: bool) -> AtifDocument:

    """

    Turn a session into the records of an ATIF 2.0 trajectories document.


    Parameters
    ----------
    session : CanonicalSession
        Session in the neutral form.
    created : datetime
        Time the document is written, with a time zone.
    with_files : bool
        Whether the attached files travel beside the records, so that a record can point to them.


    Returns
    -------
    document : AtifDocument
        One record per line of the document, and the attached files.


    Raises
    ------
    None.

    """

    builder = _Builder(session, with_files=with_files)
    for event in session.events:
        builder.add(event)
    return builder.finish(created)
