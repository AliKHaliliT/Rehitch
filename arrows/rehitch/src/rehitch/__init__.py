import logging

from rehitch.adapters.filesystem import RehitchPaths
from rehitch.core.config import RehitchConfig
from rehitch.core.logging import PACKAGE_LOGGER_NAME
from rehitch.core.version import VERSION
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

__version__ = VERSION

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
