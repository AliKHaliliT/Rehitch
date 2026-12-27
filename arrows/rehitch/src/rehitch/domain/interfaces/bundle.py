from typing import Protocol, runtime_checkable

from rehitch.domain.interfaces.filesystem import ITransactionJournal
from rehitch.domain.schemas.bundles import (
    BundleManifest,
    GitContextHint,
    ImportOptions,
    NativeSessionPackage,
    SourceOsId,
)
from rehitch.domain.schemas.provenance import HarnessId
from rehitch.domain.schemas.sessions import CanonicalSession
from rehitch.domain.schemas.transfers import WrittenTarget


@runtime_checkable
class IBundleArchiveStore(Protocol):

    """

    Port serializing, verifying, and reading portable `.rehitch` session archives.

    """

    def pack_bundle(
        self,
        manifest: BundleManifest,
        canonical_session: CanonicalSession,
        native_package: NativeSessionPackage | None,
    ) -> bytes: ...

    def refuse_taken_path(self, path: str) -> None: ...

    def write_bundle(
        self,
        path: str,
        manifest: BundleManifest,
        canonical_session: CanonicalSession,
        native_package: NativeSessionPackage | None,
        journal: ITransactionJournal,
        *,
        overwrite: bool = False,
    ) -> tuple[int, str]: ...

    def read_manifest(self, path: str) -> BundleManifest: ...

    def read_bundle(
        self,
        path: str,
    ) -> tuple[BundleManifest, CanonicalSession, NativeSessionPackage | None]: ...


@runtime_checkable
class INativeSessionPacker(Protocol):

    """

    Port capturing and restoring raw harness-native files for bare cross-machine moves.

    """

    def harness_id(self) -> HarnessId: ...

    def pack_native(
        self,
        source_path: str,
        session: CanonicalSession,
        *,
        include_memories: bool,
    ) -> NativeSessionPackage | None: ...

    def check_native(self, package: NativeSessionPackage) -> None: ...

    def unpack_native(
        self,
        package: NativeSessionPackage,
        canonical_session: CanonicalSession,
        effective_cwd: str,
        options: ImportOptions,
        journal: ITransactionJournal,
    ) -> WrittenTarget: ...


@runtime_checkable
class IWorkspaceResolver(Protocol):

    """

    Port inspecting local workspace directories, OS identity, and sanitized git repository hints.

    """

    def current_os(self) -> SourceOsId: ...

    def detect_git_context(self, cwd: str | None) -> GitContextHint | None: ...

    def read_env_values(self, cwd: str | None) -> dict[str, str]: ...

    def directory_exists(self, path: str) -> bool: ...

    def ensure_directory(self, path: str) -> str: ...

    def normalize_path(self, path: str) -> str: ...

    def paths_match(self, left: str | None, right: str | None) -> bool: ...
