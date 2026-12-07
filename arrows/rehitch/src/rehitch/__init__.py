import logging
from importlib.metadata import PackageNotFoundError, version

from rehitch.core.config import RehitchConfig
from rehitch.facade.engine import RehitchEngine, RehitchEngineBuilder
from rehitch.facade.schemas import (
    ProviderStatusReport,
    SessionInspectReport,
    SessionSummaryReport,
    SkillActionReport,
    SkillInitReport,
    TransferCountsReport,
    TransferReport,
    VerificationSummaryReport,
)

logging.getLogger("rehitch").addHandler(logging.NullHandler())

try:
    __version__ = version("rehitch")
except PackageNotFoundError:
    __version__ = "0.0.1"

__all__ = [
    "ProviderStatusReport",
    "RehitchConfig",
    "RehitchEngine",
    "RehitchEngineBuilder",
    "SessionInspectReport",
    "SessionSummaryReport",
    "SkillActionReport",
    "SkillInitReport",
    "TransferCountsReport",
    "TransferReport",
    "VerificationSummaryReport",
    "__version__",
]
