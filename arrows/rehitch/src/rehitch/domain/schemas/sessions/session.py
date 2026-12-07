from pydantic import BaseModel, ConfigDict

from rehitch.domain.schemas.events import TimelineEvent
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp


class SessionDescriptor(BaseModel):

    """

    Lightweight session metadata row cached by the catalog without message bodies.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    session_id: str
    harness: HarnessId
    source_path: str
    cwd: str | None = None
    title: str | None = None
    primary_model: str | None = None
    started_at: str | None = None
    updated_at: str | None = None
    byte_size: int = 0
    is_subagent: bool = False
    parent_session_id: str | None = None


class CanonicalSession(BaseModel):

    """

    Ordered, provenance-tagged canonical representation of one local coding session.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    session_id: str
    source_harness: HarnessId
    source_path: str
    source_sha256: str
    cwd: str | None = None
    title: str | None = None
    started_at: str | None = None
    updated_at: str | None = None
    cli_version: str | None = None
    primary_model: str | None = None
    primary_provider: str | None = None
    reasoning_effort: str | None = None
    git_branch: str | None = None
    origin_chain: tuple[OriginStamp, ...] = ()
    events: tuple[TimelineEvent, ...]
    raw_record_count: int
