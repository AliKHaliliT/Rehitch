from typing import Literal

from pydantic import BaseModel, ConfigDict

from rehitch.domain.schemas.provenance import ProvenanceRef
from rehitch.domain.schemas.text import EncodableText, NativePath

MemoryScope = Literal["project", "global", "topic"]
MemoryCategory = Literal["user", "feedback", "project", "reference", "knowledge_item"]


class MemorySnapshotEvent(BaseModel):

    """

    Persistent project, topic, or knowledge-item memory entry carried with a session.

    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: Literal["memory_snapshot"] = "memory_snapshot"
    scope: MemoryScope
    category: MemoryCategory
    title: EncodableText
    content: EncodableText
    source_path: NativePath
    timestamp: EncodableText | None = None
    turn_index: int = 0
    provenance: ProvenanceRef
