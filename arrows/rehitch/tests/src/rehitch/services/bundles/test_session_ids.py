import re
from uuid import UUID

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.domain.exceptions import CorruptSessionError
from rehitch.domain.schemas.provenance import HARNESS_IDS, HarnessId
from rehitch.services.bundles import choose_target_session_id

UUID4 = "0f8fad5b-d9cb-469f-a165-70867728950e"
UUID7 = "019b4c2e-7d3a-7c41-9f0e-5a1b2c3d4e5f"


@pytest.mark.parametrize(
    ("harness", "session_id"),
    [
        ("claude", UUID4),
        ("codex", UUID4),
        ("codex", UUID7),
        ("antigravity", UUID4),
        ("antigravity", UUID7),
        ("opencode", "ses_3f2A_b-9"),
    ],
)
def test_id_in_the_harness_own_form_is_kept(harness: HarnessId, session_id: str) -> None:
    assert choose_target_session_id(harness, session_id, preserve=True) == session_id


@pytest.mark.parametrize(
    ("harness", "session_id"),
    [
        ("claude", UUID7),
        *(
            (harness, session_id)
            for harness in ("claude", "codex", "antigravity")
            for session_id in (
                "",
                "../../../escape",
                "x && echo INJECTED",
                UUID4.replace("-", ""),
                f"{{{UUID4}}}",
                f"urn:uuid:{UUID4}",
                f"{UUID4}\n",
                f"{UUID4}/..",
            )
        ),
        *(
            ("opencode", session_id)
            for session_id in ("", "ses_", UUID4, "ses_/../../escape", "ses_a && echo INJECTED", "ses_a\n", "ses_é", "xses_a")
        ),
    ],
)
def test_id_outside_the_harness_own_form_is_refused_with_the_way_out(harness: HarnessId, session_id: str) -> None:
    with pytest.raises(CorruptSessionError, match="Drop --preserve-id"):
        choose_target_session_id(harness, session_id, preserve=True)


@pytest.mark.parametrize("harness", HARNESS_IDS)
def test_unusual_id_without_the_flag_yields_a_fresh_id_the_flag_would_accept(harness: HarnessId) -> None:
    first = choose_target_session_id(harness, "../../../escape", preserve=False)
    second = choose_target_session_id(harness, "../../../escape", preserve=False)
    assert first != second
    if harness == "opencode":
        assert re.fullmatch(r"ses_[0-9a-f]{24}", first)
    else:
        assert UUID(first).version == 4
    assert choose_target_session_id(harness, first, preserve=True) == first


@settings(derandomize=True, database=None, max_examples=300)
@given(
    harness=st.sampled_from(HARNESS_IDS),
    base=st.one_of(st.uuids().map(str), st.text(max_size=12).map(lambda s: f"ses_{s}")),
    at=st.integers(min_value=0, max_value=36),
    extra=st.text(max_size=3),
)
def test_property_a_kept_id_is_one_plain_word_of_a_path_and_a_command(
    harness: HarnessId, base: str, at: int, extra: str
) -> None:
    try:
        kept = choose_target_session_id(harness, base[:at] + extra + base[at:], preserve=True)
    except CorruptSessionError:
        return
    assert re.fullmatch(r"[0-9A-Za-z_-]+", kept)
