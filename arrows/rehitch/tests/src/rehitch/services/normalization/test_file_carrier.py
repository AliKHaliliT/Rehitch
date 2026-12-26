import base64
from typing import get_args

import pytest

from rehitch.core.config import FILE_KINDS, FileKind
from rehitch.domain.schemas.events import MediaAttachment, ToolExchangeEvent, UserMessageEvent
from rehitch.domain.schemas.provenance import HARNESS_IDS, HarnessId, ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.normalization import CarriedFiles, carry_files, classify_file

REF = ProvenanceRef(source_harness="opencode", source_session_id="files", record_index=0)


def _file(name: str, mime: str, data: bytes = b"a,b\n1,2\n") -> MediaAttachment:
    return MediaAttachment(mime_type=mime, base64_data=base64.b64encode(data).decode("ascii"), filename=name)


PNG, CSV, PDF, ZIP = (
    _file("shot.png", "image/png", b"\x89PNG"),
    _file("notes.csv", "text/csv"),
    _file("report.pdf", "application/pdf", b"%PDF-1.7"),
    _file("all.zip", "application/zip", b"PK\x00"),
)


def _session(*files: MediaAttachment) -> CanonicalSession:
    return CanonicalSession(
        session_id="files",
        source_harness="opencode",
        source_path="/workspace/files.json",
        source_sha256="a" * 64,
        events=(
            UserMessageEvent(text="Look at these.", attachments=files, turn_index=0, provenance=REF),
            ToolExchangeEvent(
                call_id="c1", tool_name="read", source_harness="opencode", arguments_json="{}", output_text="",
                output_attachments=files, turn_index=0, provenance=REF,
            ),
        ),
        raw_record_count=2,
    )


@pytest.mark.parametrize(
    ("item", "kind"),
    [
        (PNG, "images"),
        (CSV, "text"),
        (PDF, "documents"),
        (ZIP, "other"),
        (_file("logo.svg", "image/svg+xml", b"<svg/>"), "text"),
        (_file("log", "application/octet-stream", b"plain words"), "text"),
        (_file("blob", "application/octet-stream", b"\x00\xff"), "other"),
        (_file("a.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"), "documents"),
    ],
)
def test_file_is_sorted_by_what_a_model_can_do_with_it(item: MediaAttachment, kind: FileKind) -> None:
    assert classify_file(item) == kind


@pytest.mark.parametrize(
    ("target", "attached", "missing"),
    [
        ("claude", ["shot.png", "report.pdf"], ["all.zip"]),
        ("codex", ["shot.png"], ["report.pdf", "all.zip"]),
        ("antigravity", ["shot.png", "notes.csv", "report.pdf", "all.zip"], []),
        ("opencode", ["shot.png", "notes.csv", "report.pdf", "all.zip"], []),
    ],
)
def test_every_file_arrives_in_the_form_the_target_holds_or_leaves_a_note(
    target: HarnessId, attached: list[str], missing: list[str]
) -> None:
    session, count = carry_files(_session(PNG, CSV, PDF, ZIP), target, FILE_KINDS)
    user, tool = session.events
    assert isinstance(user, UserMessageEvent)
    assert isinstance(tool, ToolExchangeEvent)
    for files, text in ((user.attachments, user.text), (tool.output_attachments, tool.output_text)):
        assert [item.filename for item in files] == attached
        assert all(f"[file not carried over: {name}, " in text for name in missing)
        assert ("[file: notes.csv]\na,b\n1,2\n[end of file]" in text) is ("notes.csv" not in attached)
    assert user.text.startswith("Look at these.")
    as_text = 0 if "notes.csv" in attached else 1
    assert count == CarriedFiles(2 * len(attached), 2 * as_text, 2 * len(missing))


@pytest.mark.parametrize("target", HARNESS_IDS)
@pytest.mark.parametrize("off", get_args(FileKind))
def test_kind_that_is_turned_off_leaves_a_note_in_every_harness(target: HarnessId, off: FileKind) -> None:
    session, _ = carry_files(_session(PNG, CSV, PDF, ZIP), target, [kind for kind in FILE_KINDS if kind != off])
    user = session.events[0]
    assert isinstance(user, UserMessageEvent)
    name = {"images": "shot.png", "text": "notes.csv", "documents": "report.pdf", "other": "all.zip"}[off]
    assert f"[file not carried over: {name}, turned off in settings]" in user.text
    assert name not in [item.filename for item in user.attachments]


def test_session_without_files_is_left_as_it_is() -> None:
    session = _session()
    assert carry_files(session, "codex", ()) == (session, CarriedFiles())
