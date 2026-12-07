from typing import Protocol, runtime_checkable

from rehitch.domain.interfaces.filesystem import ITransactionJournal
from rehitch.domain.schemas.provenance import HarnessId, OriginStamp
from rehitch.domain.schemas.sessions import CanonicalSession, SessionDescriptor
from rehitch.domain.schemas.transfers import TransferOptions, WrittenTarget


@runtime_checkable
class IHarnessAdapter(Protocol):

    """

    Port encapsulating discovery, reading, writing, and resume syntax for one harness.

    """

    def harness_id(self) -> HarnessId: ...

    def detect_installation(self) -> tuple[bool, str]: ...

    def default_token_budget(self) -> int: ...

    def list_sessions(self, cwd_filter: str | None = None) -> list[SessionDescriptor]: ...

    def owns_path(self, path: str) -> bool: ...

    def read_session(self, path_or_id: str) -> CanonicalSession: ...

    def write_session(
        self,
        session: CanonicalSession,
        origin: OriginStamp,
        options: TransferOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget: ...

    def resume_command(self, target_session_id: str, cwd: str | None) -> str: ...
