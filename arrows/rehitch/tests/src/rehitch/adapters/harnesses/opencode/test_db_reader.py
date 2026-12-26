import base64
import json
import os
import sqlite3
from contextlib import closing
from hashlib import sha256
from pathlib import Path

import pytest

from rehitch.adapters.harnesses.opencode import OpenCodeAdapter
from rehitch.core.config import RehitchConfig
from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.events import (
    AssistantMessageEvent,
    ReasoningSummaryEvent,
    SubagentRunEvent,
    ToolExchangeEvent,
    UserMessageEvent,
)

FAMILY = Path(__file__).resolve().parents[5] / "fixtures" / "opencode" / "family-2.6.sql"
PNG = b"synthetic-png"


def _store(tmp_path: Path, *changes: str) -> Path:
    db_path = tmp_path / "opencode.db"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.executescript(FAMILY.read_text(encoding="utf-8"))
        for change in changes:
            conn.execute(change)
        conn.commit()
    return db_path


def _adapter(db_path: Path, config: RehitchConfig | None = None) -> OpenCodeAdapter:
    return OpenCodeAdapter(opencode_db_path=db_path, bundles_dir=db_path.parent / "bundles", config=config)


def test_session_of_a_real_opencode_database_reads_whole_and_in_order(tmp_path: Path) -> None:
    db_path = _store(tmp_path, "UPDATE session_message SET time_created = 1796637600000 - seq")
    session = _adapter(db_path).read_session(f"{db_path}#ses_parent")
    assert (session.title, session.cwd, session.primary_model) == ("Review the invoice code", "/workspace/demo", "qwen3:8b")
    assert [(type(event), getattr(event, "text", "")) for event in session.events][:5] == [
        (UserMessageEvent, "Review ses_child and this diagram."),
        (ReasoningSummaryEvent, ""),
        (AssistantMessageEvent, "I will ask a subagent."),
        (ToolExchangeEvent, ""),
        (AssistantMessageEvent, "The audit of ses_child found a rounding error."),
    ]
    (thought,) = [event for event in session.events if isinstance(event, ReasoningSummaryEvent)]
    assert (thought.summary_text, thought.opaque_signature_omitted) == ("An audit first.", True)


def test_only_direct_children_read_as_runs_and_their_status_is_the_outcome_opencode_recorded(tmp_path: Path) -> None:
    adapter = _adapter(_store(tmp_path))
    session = adapter.read_session(f"{tmp_path / 'opencode.db'}#ses_parent")
    (run,) = [event for event in session.events if isinstance(event, SubagentRunEvent)]
    assert (run.subagent_id, run.status, run.prompt, run.final_output) == (
        "ses_child", "failed", "Audit app.py", "Rounding is off."
    )
    assert [step.tool_name for step in run.tool_steps] == ["read"]
    parents = {item.session_id: item.parent_session_id for item in adapter.list_sessions()}
    assert parents == {"ses_parent": None, "ses_child": "ses_parent", "ses_grandchild": "ses_child"}


@pytest.mark.parametrize("in_table", [False, True], ids=["blobs folder", "blob table"])
def test_files_opencode_stores_by_hash_come_back_and_a_lost_one_is_named(tmp_path: Path, in_table: bool) -> None:
    digest = sha256(PNG).hexdigest()
    db_path = _store(tmp_path)
    if in_table:
        with closing(sqlite3.connect(db_path)) as conn:
            conn.execute("INSERT INTO blob VALUES (?, 'image/png', ?, 1, 1, ?, 0)", (digest, len(PNG), PNG))
            conn.commit()
    else:
        (tmp_path / "blobs").mkdir()
        (tmp_path / "blobs" / digest).write_bytes(PNG)
    first = _adapter(db_path).read_session(f"{db_path}#ses_parent").events[0]
    assert isinstance(first, UserMessageEvent)
    kept, lost = first.attachments
    assert (kept.mime_type, base64.b64decode(kept.base64_data)) == ("image/png", PNG)
    assert (lost.mime_type, base64.b64decode(lost.base64_data)) == (
        "text/plain", b"[media unavailable: lost.png (image/png)]"
    )


def test_file_opencode_stores_by_hash_counts_against_the_size_limit(tmp_path: Path) -> None:
    db_path = _store(tmp_path)
    (tmp_path / "blobs").mkdir()
    (tmp_path / "blobs" / sha256(PNG).hexdigest()).write_bytes(b"x" * 50_000)
    with pytest.raises(CorruptSessionError, match="exceeds maximum"):
        _adapter(db_path, RehitchConfig(max_source_bytes=20_000)).read_session(f"{db_path}#ses_parent")


def test_loaded_skill_and_background_result_reach_the_session_and_a_subagent_report_only_its_run(tmp_path: Path) -> None:
    db_path = _store(tmp_path)
    notices = (
        ("msg_s8", "skill", 8, {"skill": "tidy", "name": "tidy", "text": "Tidy up first."}),
        ("msg_s9", "synthetic", 9, {"description": "npm test", "text": '<background-result kind="shell">2 failed</background-result>'}),
    )
    with closing(sqlite3.connect(db_path)) as conn:
        for message_id, kind, seq, data in notices:
            row = (message_id, kind, seq, json.dumps({**data, "time": {"created": 1796637600000}}))
            conn.execute("INSERT INTO session_message VALUES (?, 'ses_parent', ?, ?, 0, 0, ?)", row)
        conn.commit()
    events = _adapter(db_path).read_session(f"{db_path}#ses_parent").events
    carried = {event.tool_name: event.output_text for event in events if isinstance(event, ToolExchangeEvent)}
    assert carried["opencode_skill"] == "Tidy up first."
    assert "2 failed" in carried["opencode_notice"]
    assert not any("Rounding is off." in text for text in carried.values())


def test_sessions_that_name_each_other_as_parent_read_without_end(tmp_path: Path) -> None:
    db_path = _store(tmp_path, "UPDATE session_v2 SET parent_id = 'ses_grandchild' WHERE id = 'ses_parent'")
    session = _adapter(db_path).read_session(f"{db_path}#ses_parent")
    assert [event.subagent_id for event in session.events if isinstance(event, SubagentRunEvent)] == ["ses_child"]


def test_windows_folder_of_a_session_reads_in_the_form_of_the_host(tmp_path: Path) -> None:
    db_path = _store(tmp_path, "UPDATE session_v2 SET directory = 'D:/Work/demo' WHERE id = 'ses_parent'")
    adapter = _adapter(db_path)
    expected = "D:\\Work\\demo" if os.name == "nt" else "D:/Work/demo"
    assert adapter.read_session(f"{db_path}#ses_parent").cwd == expected
    assert next(item.cwd for item in adapter.list_sessions() if item.session_id == "ses_parent") == expected
