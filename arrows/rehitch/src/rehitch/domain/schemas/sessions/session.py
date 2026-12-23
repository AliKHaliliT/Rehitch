from pydantic import BaseModel, ConfigDict

from rehitch.domain.schemas.events import TimelineEvent
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.text import EncodableText, NativePath


class SessionDescriptor(BaseModel):

    """

    Lightweight session metadata row cached by the catalog without message bodies.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    session_id: EncodableText
    harness: HarnessId
    source_path: NativePath
    cwd: NativePath | None = None
    title: EncodableText | None = None
    primary_model: EncodableText | None = None
    started_at: EncodableText | None = None
    updated_at: EncodableText | None = None
    byte_size: int = 0
    is_subagent: bool = False
    parent_session_id: EncodableText | None = None


class CanonicalSession(BaseModel):

    """

    Ordered, provenance-tagged canonical representation of one local coding session.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    session_id: EncodableText
    source_harness: HarnessId
    source_path: NativePath
    source_sha256: EncodableText
    cwd: NativePath | None = None
    title: EncodableText | None = None
    started_at: EncodableText | None = None
    updated_at: EncodableText | None = None
    cli_version: EncodableText | None = None
    primary_model: EncodableText | None = None
    primary_provider: EncodableText | None = None
    reasoning_effort: EncodableText | None = None
    git_branch: EncodableText | None = None
    origin_chain: tuple[OriginStamp, ...] = ()
    events: tuple[TimelineEvent, ...]
    raw_record_count: int
