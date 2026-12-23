from typing import Literal

from pydantic import BaseModel, ConfigDict

from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.text import EncodableText, NativePath

ArtifactKind = Literal["plan", "todo_list", "walkthrough", "task_checklist", "other"]


class TodoItem(BaseModel):

    """

    Normalized task or checklist entry carried inside an artifact snapshot.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    item_id: EncodableText
    content: EncodableText
    status: Literal["pending", "in_progress", "completed", "cancelled"]
    priority: Literal["high", "medium", "low"] | None = None


class ArtifactSnapshotEvent(BaseModel):

    """

    Chronological snapshot of a harness plan, task list, walkthrough, or checklist artifact.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["artifact_snapshot"] = "artifact_snapshot"
    artifact_kind: ArtifactKind
    title: EncodableText
    source_relpath: NativePath
    content: EncodableText
    todo_items: tuple[TodoItem, ...] = ()
    timestamp: EncodableText | None = None
    turn_index: int
    provenance: ProvenanceRef
