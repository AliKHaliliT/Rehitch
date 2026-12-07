from typing import Literal

from pydantic import BaseModel, ConfigDict

HarnessId = Literal["claude", "codex", "antigravity", "opencode"]

HARNESS_IDS: tuple[HarnessId, ...] = ("claude", "codex", "antigravity", "opencode")


class ProvenanceRef(BaseModel):

    """

    Exact source coordinate locating one native record or block behind a canonical event.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_harness: HarnessId
    source_session_id: str
    record_index: int
    block_index: int | None = None
    native_record_type: str | None = None
    native_id: str | None = None


class OriginStamp(BaseModel):

    """

    Single cross-harness hop record forming an ordered chain of prior transfers.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_harness: HarnessId
    source_session_id: str
    source_path: str
    primary_model: str | None = None
    reasoning_effort: str | None = None
    cwd: str | None = None
    transferred_at: str
    prior_hops: tuple[OriginStamp, ...] = ()


OriginStamp.model_rebuild()
