from typing import Literal

from pydantic import BaseModel, ConfigDict

from rehitch.domain.schemas.text import EncodableText, NativePath

HarnessId = Literal["claude", "codex", "antigravity", "opencode"]

HARNESS_IDS: tuple[HarnessId, ...] = ("claude", "codex", "antigravity", "opencode")
HARNESS_NAMES: dict[HarnessId, str] = {
    "claude": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
    "opencode": "OpenCode",
}


class ProvenanceRef(BaseModel):

    """

    Exact source coordinate locating one native record or block behind a canonical event.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_harness: HarnessId
    source_session_id: EncodableText
    record_index: int
    block_index: int | None = None
    native_record_type: EncodableText | None = None
    native_id: EncodableText | None = None


class OriginStamp(BaseModel):

    """

    Single cross-harness hop record forming an ordered chain of prior transfers.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_harness: HarnessId
    source_session_id: EncodableText
    source_path: NativePath
    primary_model: EncodableText | None = None
    reasoning_effort: EncodableText | None = None
    cwd: NativePath | None = None
    transferred_at: EncodableText
    prior_hops: tuple[OriginStamp, ...] = ()


OriginStamp.model_rebuild()
