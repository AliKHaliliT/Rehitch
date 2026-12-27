import pytest

from rehitch.domain.schemas.events import UserMessageEvent
from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.services.formatting import choose_title


@pytest.mark.parametrize(
    ("own", "prompt", "title"),
    [
        ("Shop", "Fix it", "Shop"),
        (None, "[Turn 1 of this session was left out.]\n\n  Fix it \nnow", "Fix it"),
        (None, "x" * 81, "x" * 77 + "..."),
        (None, "\n", "Rehitch from codex"),
    ],
)
def test_session_without_a_title_is_named_after_what_the_user_wrote(own: str | None, prompt: str, title: str) -> None:
    ref = ProvenanceRef(source_harness="codex", source_session_id="s", record_index=0)
    session = CanonicalSession(
        session_id="s", source_harness="codex", source_path="/s", source_sha256="a" * 64, title=own, raw_record_count=1,
        events=(UserMessageEvent(text=prompt, turn_index=0, provenance=ref),),
    )
    assert choose_title(session, "codex") == title
