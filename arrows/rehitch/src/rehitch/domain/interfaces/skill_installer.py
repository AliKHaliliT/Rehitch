from typing import Protocol, runtime_checkable

from rehitch.domain.schemas.provenance import HarnessId


@runtime_checkable
class ISkillInstaller(Protocol):

    """

    Port installing and removing managed `/rehitch` skills across harness homes.

    """

    def install_all(self, dry_run: bool) -> list[tuple[HarnessId, str, str]]: ...

    def uninstall_all(self, dry_run: bool) -> list[tuple[HarnessId, str, str]]: ...
