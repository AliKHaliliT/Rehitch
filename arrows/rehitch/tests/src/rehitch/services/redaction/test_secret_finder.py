import base64
import time

import pytest

from rehitch.domain.schemas.events import MediaAttachment, ToolExchangeEvent, UserMessageEvent
from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.redaction import SecretFinder, session_texts

# Built from pieces, so no scanner takes this file for a leak.
LETTERS = "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7bC0eF"
GITHUB = "gh" + "p_" + LETTERS + "aaaa"
AWS = "AK" + "IA" + "ABCDEFGHIJKLMNOP"
KEY_BLOCK = "-----BEGIN RSA PRIVATE " + "KEY-----\nabc\n-----END RSA PRIVATE " + "KEY-----"


@pytest.mark.parametrize(
    ("text", "clean"),
    [
        (f"use {GITHUB} now", "use [redacted: github-token] now"),
        (f"id={AWS};", "id=[redacted: aws-access-key];"),
        (f"sk-ant-{LETTERS}", "[redacted: anthropic-key]"),
        (f"sk-proj-{LETTERS}", "[redacted: openai-key]"),
        (f"a\n{KEY_BLOCK}\nb", "a\n[redacted: private-key]\nb"),
        ("postgres://app:hunter22@db/x", "postgres://app:[redacted: url-password]@db/x"),
        (f"Authorization: Bearer {LETTERS}", "Authorization: Bearer [redacted: authorization]"),
        ('{"password": "corr3ct-horse"}', '{"password": "[redacted: named-secret]"}'),
        ('{\\"api_key\\": \\"v4lue-of-key\\"}', '{\\"api_key\\": \\"[redacted: named-secret]\\"}'),
    ],
)
def test_secret_of_a_known_form_or_name_becomes_a_label(text: str, clean: str) -> None:
    assert SecretFinder({}).redact_text(text) == clean


@pytest.mark.parametrize(
    "text",
    [
        "max_tokens = 200000000",
        "token: required",
        'api_key=os.environ["KEY"]',
        "secret = settings.API_KEY_V2",
        "password = get_password()",
        "commit 3f786850e387550fdab836ed7e6dc881de23001b",
        "the token budget of a session",
    ],
)
def test_ordinary_code_and_prose_stay_as_they_are(text: str) -> None:
    assert SecretFinder({}).redact_text(text) == text


def test_value_of_the_project_is_found_plain_and_inside_json_and_named_by_its_variable() -> None:
    finder = SecretFinder({"DB_PASS": 'p"ss\\word'}, ["Project Falcon", "regex:ticket-[0-9]+"])
    assert finder.redact_text('p"ss\\word') == "[redacted: DB_PASS]"
    assert finder.redact_text('{"x":"p\\"ss\\\\word"}') == '{"x":"[redacted: DB_PASS]"}'
    assert finder.redact_text("project falcon, ticket-42") == "[redacted: own-list], [redacted: own-list]"


def test_pattern_of_the_user_that_is_not_valid_is_named() -> None:
    with pytest.raises(ValueError, match="regex:"):
        SecretFinder({}, ["regex:("])


def test_whole_session_is_redacted_and_its_paths_and_files_are_not() -> None:
    ref = ProvenanceRef(source_harness="claude", source_session_id="s", record_index=0)
    image = MediaAttachment(mime_type="image/png", base64_data=GITHUB, filename=f"{GITHUB}.png")
    session = CanonicalSession(
        session_id="s",
        source_harness="claude",
        source_path=f"/x/{GITHUB}",
        source_sha256="a" * 64,
        cwd="/x",
        title=f"About {GITHUB}",
        events=(
            UserMessageEvent(text=GITHUB, attachments=(image,), turn_index=0, provenance=ref),
            ToolExchangeEvent(
                call_id="c", tool_name="Bash", source_harness="claude", arguments_json=f'{{"command":"echo {GITHUB}"}}',
                output_text=GITHUB, turn_index=0, provenance=ref,
            ),
        ),
        raw_record_count=2,
    )
    finder = SecretFinder({})
    clean = finder.redact_session(session)
    assert not any(GITHUB in text for text in session_texts(clean))
    user = clean.events[0]
    assert isinstance(user, UserMessageEvent)
    assert user.attachments[0].base64_data == GITHUB
    assert clean.source_path == session.source_path
    assert finder.search(session_texts(session)).found == {"github-token": 1}
    assert finder.search(session_texts(clean)).found == {}


def test_random_looking_string_is_counted_and_left() -> None:
    finder = SecretFinder({})
    assert finder.search([f"blob {LETTERS}{LETTERS}", "3f786850e387550fdab836ed7e6dc881de23001b"]) == ({}, 1)


@pytest.mark.parametrize(
    "piece", ["eyJ" * 10, "-----BEGIN PRIVATE " + "KEY-----", "password", "a://b:", "a.", "sk-", "secret=", "bearer "]
)
def test_crafted_text_is_searched_in_time_that_grows_with_its_length_alone(piece: str) -> None:
    finder = SecretFinder({})
    text = piece * (200_000 // len(piece))
    started = time.perf_counter()
    finder.redact_text(text)
    assert time.perf_counter() - started < 5


def test_attached_text_file_is_searched_and_redacted_and_a_picture_is_left() -> None:
    ref = ProvenanceRef(source_harness="claude", source_session_id="s", record_index=0)
    lines = f"PORT=8080\nTOKEN={GITHUB}\n"
    env = MediaAttachment(mime_type="text/plain", base64_data=base64.b64encode(lines.encode()).decode(), filename=".env")
    picture = MediaAttachment(mime_type="image/png", base64_data=base64.b64encode(GITHUB.encode()).decode(), filename="a.png")
    session = CanonicalSession(
        session_id="s", source_harness="claude", source_path="/s", source_sha256="a" * 64, raw_record_count=2,
        events=(
            UserMessageEvent(text="Look at @.env", attachments=(env, picture), turn_index=0, provenance=ref),
            ToolExchangeEvent(
                call_id="c", tool_name="Read", source_harness="claude", arguments_json="{}", output_text="",
                output_attachments=(env,), turn_index=0, provenance=ref,
            ),
        ),
    )
    finder = SecretFinder({})
    assert finder.search(session_texts(session)).found == {"github-token": 1}
    user, tool = finder.redact_session(session).events
    assert isinstance(user, UserMessageEvent)
    assert isinstance(tool, ToolExchangeEvent)
    clean = b"PORT=8080\nTOKEN=[redacted: github-token]\n"
    assert [base64.b64decode(file.base64_data) for file in (*user.attachments, *tool.output_attachments)] == [clean, GITHUB.encode(), clean]
