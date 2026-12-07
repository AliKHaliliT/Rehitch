from typing import Literal

from pydantic import BaseModel, ConfigDict

from rehitch.domain.schemas.provenance import ProvenanceRef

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
    title: str
    content: str
    source_path: str
    timestamp: str | None = None
    turn_index: int = 0
    provenance: ProvenanceRef
