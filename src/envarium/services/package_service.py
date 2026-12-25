"""包管理编排：读取快照、安装、卸载、升级与版本查询。"""

from __future__ import annotations

from collections.abc import Sequence

from envarium.core.cancellation import CancelToken
from envarium.core.errors import AppError
from envarium.core.models import (
    DependencyCheck,
    Environment,
    Package,
    PackageSnapshot,
    PackageSource,
)
from envarium.core.ports import EnvironmentOperator, LineSink


class PackageService:
    """对 UI 暴露的包管理唯一入口。"""

    def __init__(self, operations: EnvironmentOperator) -> None:
        self._operations = operations

    def list(self, environment: Environment) -> list[Package]:
        packages = self._operations.list_packages(environment)
        return sorted(packages, key=lambda package: package.name.lower())

    def inspect(self, environment: Environment) -> PackageSnapshot:
        packages = self.list(environment)
        try:
            dependency_check = self._operations.check_dependencies(environment)
        except AppError as error:
            dependency_check = DependencyCheck(error=error.message)
        return PackageSnapshot(packages=packages, dependency_check=dependency_check)

    def install(
        self,
        environment: Environment,
        specs: Sequence[str],
        source: PackageSource,
        log: LineSink,
        cancel: CancelToken,
    ) -> None:
        self._operations.install(environment, specs, source, log, cancel)

    def uninstall(
        self, environment: Environment, package: Package, log: LineSink, cancel: CancelToken
    ) -> None:
        self._operations.uninstall(environment, package, log, cancel)

    def versions(self, environment: Environment, package: Package) -> list[str]:
        return self._operations.list_package_versions(environment, package)

    def upgrade(
        self,
        environment: Environment,
        package: Package,
        version: str | None,
        log: LineSink,
        cancel: CancelToken,
    ) -> None:
        self._operations.upgrade(environment, package, version, log, cancel)

    def upgrade_all(
        self,
        environment: Environment,
        packages: Sequence[Package],
        log: LineSink,
        cancel: CancelToken,
    ) -> None:
        self._operations.upgrade_all(environment, packages, log, cancel)
