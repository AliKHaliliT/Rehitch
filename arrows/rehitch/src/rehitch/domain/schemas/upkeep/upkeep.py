from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.text import EncodableText, NativePath


class MoveRecord(BaseModel):

    """

    One finished transfer, with what the new session held when it was made.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    source_harness: HarnessId
    source_session_id: EncodableText
    target_harness: HarnessId
    target_session_id: EncodableText
    target_path: NativePath
    cwd: NativePath | None = None
    turns: str | None = None
    fingerprint: str
    moved_at: str


class BackupRecord(BaseModel):

    """

    One bundle that holds a copy a later transfer took the place of.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    file_name: str
    source_harness: HarnessId
    source_session_id: EncodableText
    target_harness: HarnessId
    target_session_id: EncodableText
    made_at: str


class StoredFile(BaseModel):

    """

    One file in Rehitch's own folder that a cleanup looks at.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["backup", "archive"]
    path: str
    byte_size: int = Field(ge=0)
    made_at: str


class CleanOutcome(BaseModel):

    """

    What a cleanup deletes, or would delete, and what it keeps.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    removable: tuple[StoredFile, ...] = ()
    kept: tuple[StoredFile, ...] = ()
    deleted: bool = False
    notes: tuple[EncodableText, ...] = ()
