import logging
from importlib.metadata import PackageNotFoundError, version

from rehitch.adapters.filesystem import RehitchPaths
from rehitch.core.config import RehitchConfig
from rehitch.core.logging import PACKAGE_LOGGER_NAME
from rehitch.domain.exceptions import (
    AmbiguousSessionError,
    CorruptSessionError,
    EmptyTimelineError,
    RehitchError,
    SessionNotFoundError,
    TargetConflictError,
    TurnBoundaryError,
    UnsupportedVersionError,
    VerificationFailedError,
    WorkspaceResolutionError,
)
from rehitch.facade.engine import RehitchEngine, RehitchEngineBuilder
from rehitch.facade.schemas import (
    BundleInspectReport,
    ExportReport,
    GitContextReport,
    ImportReport,
    ProviderStatusReport,
    SessionInspectReport,
    SessionSummaryReport,
    SkillActionReport,
    SkillInitReport,
    TransferCountsReport,
    TransferReport,
    VerificationSummaryReport,
)

logging.getLogger(PACKAGE_LOGGER_NAME).addHandler(logging.NullHandler())

try:
    __version__ = version("rehitch")
except PackageNotFoundError:
    __version__ = "0.0.1"

__all__ = [
    "AmbiguousSessionError",
    "BundleInspectReport",
    "CorruptSessionError",
    "EmptyTimelineError",
    "ExportReport",
    "GitContextReport",
    "ImportReport",
    "ProviderStatusReport",
    "RehitchConfig",
    "RehitchEngine",
    "RehitchEngineBuilder",
    "RehitchError",
    "RehitchPaths",
    "SessionInspectReport",
    "SessionNotFoundError",
    "SessionSummaryReport",
    "SkillActionReport",
    "SkillInitReport",
    "TargetConflictError",
    "TransferCountsReport",
    "TransferReport",
    "TurnBoundaryError",
    "UnsupportedVersionError",
    "VerificationFailedError",
    "VerificationSummaryReport",
    "WorkspaceResolutionError",
    "__version__",
]
