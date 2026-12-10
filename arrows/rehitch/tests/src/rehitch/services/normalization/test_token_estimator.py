import base64
import json
import struct

from hypothesis import given, settings
from hypothesis import strategies as st

from rehitch.domain.schemas.artifacts import ArtifactSnapshotEvent, TodoItem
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
from rehitch.services.normalization import (
    estimate_attachment_tokens,
    estimate_event_tokens,
    estimate_text_tokens,
)


def _ref(
    session_id: str = "s1",
    record_index: int = 0,
    native_type: str | None = None,
    native_id: str | None = None,
) -> ProvenanceRef:
    return ProvenanceRef(
        source_harness="claude",
        source_session_id=session_id,
        record_index=record_index,
        native_record_type=native_type,
        native_id=native_id,
    )


def _png_b64(width: int, height: int, extra_bytes: int = 0) -> str:
    header = (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">II", width, height)
        + b"\x08\x02\x00\x00\x00"
        + (b"\x00" * extra_bytes)
    )
    return base64.b64encode(header).decode("ascii")


def _gif_b64(width: int, height: int) -> str:
    header = b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00"
    return base64.b64encode(header).decode("ascii")


def _jpeg_b64(width: int, height: int) -> str:
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof0 = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return base64.b64encode(b"\xff\xd8" + app0 + sof0 + b"\xff\xd9").decode("ascii")


def _webp_vp8l_b64(width: int, height: int) -> str:
    packed = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    header = (
        b"RIFF"
        + struct.pack("<I", 22)
        + b"WEBP"
        + b"VP8L"
        + struct.pack("<I", 10)
        + b"\x2f"
        + struct.pack("<I", packed)
        + (b"\x00" * 5)
    )
    return base64.b64encode(header).decode("ascii")


def _webp_vp8x_b64(width: int, height: int) -> str:
    header = (
        b"RIFF"
        + struct.pack("<I", 22)
        + b"WEBP"
        + b"VP8X"
        + struct.pack("<I", 10)
        + b"\x00\x00\x00\x00"
        + (width - 1).to_bytes(3, "little")
        + (height - 1).to_bytes(3, "little")
    )
    return base64.b64encode(header).decode("ascii")


@settings(derandomize=True, database=None, max_examples=50)
@given(
    text=st.text(max_size=200),
    huge_id=st.text(min_size=1, max_size=200),
    turn_a=st.integers(min_value=0, max_value=10),
    turn_b=st.integers(min_value=11, max_value=500),
)
def test_property_provenance_metadata_never_changes_event_token_estimate(
    text: str,
    huge_id: str,
    turn_a: int,
    turn_b: int,
) -> None:
    small_ref = _ref("a", 0)
    heavy_ref = _ref(
        session_id="session-" + huge_id + ("x" * 200),
        record_index=999_999,
        native_type="assistant_message_payload_record",
        native_id="msg_" + ("0123456789abcdef" * 12),
    )

    user_a = UserMessageEvent(text=text, timestamp=None, turn_index=turn_a, provenance=small_ref)
    user_b = UserMessageEvent(
        text=text,
        timestamp="2026-12-10T22:00:00.123456Z",
        turn_index=turn_b,
        provenance=heavy_ref,
    )
    assert estimate_event_tokens(user_a) == estimate_event_tokens(user_b)

    tool_a = ToolExchangeEvent(
        call_id="c1",
        tool_name="Read",
        source_harness="claude",
        arguments_json='{"path":"a.py"}',
        output_text=text,
        turn_index=turn_a,
        provenance=small_ref,
    )
    tool_b = ToolExchangeEvent(
        call_id="call_" + ("z" * 250),
        tool_name="Read",
        source_harness="antigravity",
        arguments_json='{"path":"a.py"}',
        output_text=text,
        timestamp="2026-12-10T22:00:00Z",
        completed_at="2026-12-10T22:00:05Z",
        turn_index=turn_b,
        provenance=heavy_ref,
    )
    assert estimate_event_tokens(tool_a) == estimate_event_tokens(tool_b)


@settings(derandomize=True, database=None, max_examples=50)
@given(text=st.text(min_size=1, max_size=200))
def test_property_text_token_estimate_is_positive_and_monotonic(text: str) -> None:
    single = estimate_text_tokens(text)
    doubled = estimate_text_tokens(text + "\n" + text)
    assert single >= 1
    assert doubled >= single


def test_text_estimator_handles_empty_short_json_dense_symbols_and_scripts() -> None:
    assert estimate_text_tokens("") == 0

    short_prompt = UserMessageEvent(
        text="Can you fix the failing unit test in window_fitter.py?",
        turn_index=0,
        provenance=_ref("550e8400-e29b-41d4-a716-446655440000", 12, "user", "msg_01XYZ"),
    )
    assert 12 <= estimate_event_tokens(short_prompt) <= 24

    minified_json = json.dumps(
        [{"id": f"rec_{i:04d}", "ts": 1765368000 + i, "ok": i % 2 == 0} for i in range(80)],
        separators=(",", ":"),
    )
    naive_json_est = len(minified_json.encode("utf-8")) // 4
    assert estimate_text_tokens(minified_json) > int(naive_json_est * 1.25)

    dense_symbols = "\n".join(
        f"m[{i}]=((a[{i}]^0x{i:02x})&(b[{i}]>>2));#!=?:+-*/[]{{}}()" for i in range(60)
    )
    naive_dense_est = len(dense_symbols.encode("utf-8")) // 4
    assert estimate_text_tokens(dense_symbols) > naive_dense_est * 2

    # Non-ASCII scripts produce positive bounded estimates proportional to script density.
    cjk = "请检查这个项目的会话转换逻辑确保不会丢失关键上下文" * 10
    persian = "سلام این یک متن آزمایشی برای بررسی دقت برآورد توکن است " * 10
    assert estimate_text_tokens(cjk) >= int(len(cjk) * 0.9)
    assert estimate_text_tokens(persian) >= int(len(persian.replace(" ", "")) * 0.5)


def test_image_attachments_estimate_tokens_from_raster_headers_without_base64_inflation() -> None:
    # 1920x1080 scales to 1568x882 -> ceil(1,382,976 / 750) = 1844, clamped to 1600.
    png_1080p = MediaAttachment(mime_type="image/png", base64_data=_png_b64(1920, 1080))
    assert estimate_attachment_tokens(png_1080p) == 1_600

    # Data-URI prefix and 1 MB of trailing image bytes must still size by 256x256 dimensions (= 256 floor).
    png_icon = MediaAttachment(
        mime_type="image/png",
        base64_data="data:image/png;base64," + _png_b64(256, 256, extra_bytes=1_000_000),
    )
    assert estimate_attachment_tokens(png_icon) == 256

    # 800x600 GIF -> 480,000 / 750 = 640 tokens.
    gif_800x600 = MediaAttachment(mime_type="image/gif", base64_data=_gif_b64(800, 600))
    assert estimate_attachment_tokens(gif_800x600) == 640

    # 1280x720 JPEG -> ceil(921,600 / 750) = 1229 tokens.
    jpeg_720p = MediaAttachment(mime_type="image/jpeg", base64_data=_jpeg_b64(1280, 720))
    assert estimate_attachment_tokens(jpeg_720p) == 1_229

    # 1024x768 WebP VP8L -> ceil(786,432 / 750) = 1049 tokens; 1920x1080 WebP VP8X -> clamped 1600.
    assert estimate_attachment_tokens(MediaAttachment(mime_type="image/webp", base64_data=_webp_vp8l_b64(1024, 768))) == 1_049
    assert estimate_attachment_tokens(MediaAttachment(mime_type="image/webp", base64_data=_webp_vp8x_b64(1920, 1080))) == 1_600

    # Non-image MIME types and undecodable headers fall back conservatively to 512 tokens.
    assert estimate_attachment_tokens(MediaAttachment(mime_type="application/pdf", base64_data="AAAA" * 100)) == 512
    assert estimate_attachment_tokens(MediaAttachment(mime_type="image/png", base64_data="not-a-valid-png")) == 512


def test_every_timeline_event_variant_contributes_visible_payload() -> None:
    ref = _ref()
    extra = " extra context token payload" * 20
    pairs: list[tuple[TimelineEvent, TimelineEvent]] = [
        (
            UserMessageEvent(text="hi", turn_index=0, provenance=ref),
            UserMessageEvent(text="hi" + extra, turn_index=0, provenance=ref),
        ),
        (
            AssistantMessageEvent(text="ok", turn_index=0, provenance=ref),
            AssistantMessageEvent(text="ok" + extra, turn_index=0, provenance=ref),
        ),
        (
            ReasoningSummaryEvent(summary_text="plan", turn_index=0, provenance=ref),
            ReasoningSummaryEvent(summary_text="plan" + extra, turn_index=0, provenance=ref),
        ),
        (
            ToolExchangeEvent(
                call_id="c1",
                tool_name="Bash",
                source_harness="claude",
                arguments_json="{}",
                output_text="ok",
                turn_index=0,
                provenance=ref,
            ),
            ToolExchangeEvent(
                call_id="c1",
                tool_name="Bash",
                source_harness="claude",
                arguments_json="{}",
                output_text="ok" + extra,
                turn_index=0,
                provenance=ref,
            ),
        ),
        (
            StateSwitchEvent(switch_type="model", new_value="m1", turn_index=0, provenance=ref),
            StateSwitchEvent(switch_type="model", new_value="m1" + extra, turn_index=0, provenance=ref),
        ),
        (
            SubagentRunEvent(
                subagent_id="s1",
                role_or_name="Auditor",
                prompt="check",
                status="completed",
                tool_steps=(),
                final_output="done",
                turn_index=0,
                provenance=ref,
            ),
            SubagentRunEvent(
                subagent_id="s1",
                role_or_name="Auditor",
                prompt="check",
                status="completed",
                tool_steps=(SubagentStepSummary(tool_name="Read", arguments_preview="{}", output_preview=extra),),
                final_output="done",
                turn_index=0,
                provenance=ref,
            ),
        ),
        (
            ArtifactSnapshotEvent(
                artifact_kind="plan",
                title="plan.md",
                source_relpath="plan.md",
                content="short",
                todo_items=(),
                turn_index=0,
                provenance=ref,
            ),
            ArtifactSnapshotEvent(
                artifact_kind="plan",
                title="plan.md",
                source_relpath="plan.md",
                content="short",
                todo_items=(TodoItem(item_id="1", content=extra, status="pending"),),
                turn_index=0,
                provenance=ref,
            ),
        ),
        (
            MemorySnapshotEvent(
                scope="project",
                category="project",
                title="MEMORY.md",
                content="rule",
                source_path="/repo/MEMORY.md",
                provenance=ref,
            ),
            MemorySnapshotEvent(
                scope="project",
                category="project",
                title="MEMORY.md",
                content="rule" + extra,
                source_path="/repo/MEMORY.md",
                provenance=ref,
            ),
        ),
        (
            CompactionEvent(summary_text="sum", turn_index=0, provenance=ref),
            CompactionEvent(summary_text="sum" + extra, turn_index=0, provenance=ref),
        ),
        (
            InterruptedTurnEvent(reason="dangling_user_prompt", discarded_event_count=1, turn_index=0, provenance=ref),
            InterruptedTurnEvent(
                reason="dangling_user_prompt",
                discarded_event_count=1,
                partial_user_preview=extra,
                turn_index=0,
                provenance=ref,
            ),
        ),
    ]
    for base, larger in pairs:
        assert estimate_event_tokens(larger) > estimate_event_tokens(base)
