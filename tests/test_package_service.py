from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from envarium.core.cancellation import CancelToken
from envarium.core.errors import AppError
from envarium.core.models import (
    DependencyCheck,
    Environment,
    EnvKind,
    Package,
    PackageSnapshot,
    PackageSource,
)
from envarium.core.ports import LineSink
from envarium.services.package_service import PackageService


def make_environment(tmp_path: Path) -> Environment:
    path = tmp_path / "env"
    path.mkdir()
    interpreter = path / "python.exe"
    interpreter.write_bytes(b"")
    return Environment(
        name="env", path=path, kind=EnvKind.VENV, version="3.12.0", interpreter=interpreter
    )


class FakeOperator:
    def __init__(self) -> None:
        self.packages: list[Package] = []
        self.check: DependencyCheck | Exception = DependencyCheck()
        self.versions_result: list[str] = []
        self.calls: list[tuple[object, ...]] = []

    def list_packages(self, environment: Environment) -> list[Package]:
        self.calls.append(("list_packages", environment))
        return list(self.packages)

    def check_dependencies(self, environment: Environment) -> DependencyCheck:
        self.calls.append(("check_dependencies", environment))
        if isinstance(self.check, Exception):
            raise self.check
        return self.check

    def list_package_versions(self, environment: Environment, package: Package) -> list[str]:
        self.calls.append(("list_package_versions", environment, package))
        return list(self.versions_result)

    def upgrade(
        self,
        environment: Environment,
        package: Package,
        version: str | None,
        log: LineSink,
        cancel: CancelToken,
    ) -> None:
        self.calls.append(("upgrade", environment, package, version, log, cancel))

    def upgrade_all(
        self,
        environment: Environment,
        packages: Sequence[Package],
        log: LineSink,
        cancel: CancelToken,
    ) -> None:
        self.calls.append(("upgrade_all", environment, tuple(packages), log, cancel))


def test_inspect_returns_sorted_snapshot_with_dependency_check(tmp_path: Path) -> None:
    environment = make_environment(tmp_path)
    operator = FakeOperator()
    operator.packages = [
        Package(name="requests", version="2.32.0", source=PackageSource.PYPI),
        Package(name="numpy", version="2.0.0"),
    ]
    operator.check = DependencyCheck(issues=["conflict"])
    service = PackageService(operator)

    snapshot = service.inspect(environment)

    assert isinstance(snapshot, PackageSnapshot)
    assert [package.name for package in snapshot.packages] == ["numpy", "requests"]
    assert snapshot.dependency_check == DependencyCheck(issues=["conflict"])
    assert operator.calls == [
        ("list_packages", environment),
        ("check_dependencies", environment),
    ]


def test_inspect_keeps_packages_when_dependency_check_fails(tmp_path: Path) -> None:
    environment = make_environment(tmp_path)
    operator = FakeOperator()
    operator.packages = [Package(name="numpy", version="2.0.0")]
    operator.check = AppError("pip 不可用")
    service = PackageService(operator)

    snapshot = service.inspect(environment)

    assert [package.name for package in snapshot.packages] == ["numpy"]
    assert snapshot.dependency_check.issues == []
    assert snapshot.dependency_check.error == "pip 不可用"


def test_list_returns_sorted_packages(tmp_path: Path) -> None:
    environment = make_environment(tmp_path)
    operator = FakeOperator()
    operator.packages = [
        Package(name="Requests", version="2.32.0"),
        Package(name="numpy", version="2.0.0"),
    ]
    service = PackageService(operator)

    packages = service.list(environment)

    assert [package.name for package in packages] == ["numpy", "Requests"]


def test_versions_delegates(tmp_path: Path) -> None:
    environment = make_environment(tmp_path)
    operator = FakeOperator()
    operator.versions_result = ["2.0.0", "1.0.0"]
    package = Package(name="numpy", version="1.0.0")
    service = PackageService(operator)

    assert service.versions(environment, package) == ["2.0.0", "1.0.0"]
    assert operator.calls == [("list_package_versions", environment, package)]


def test_upgrade_delegates(tmp_path: Path) -> None:
    environment = make_environment(tmp_path)
    operator = FakeOperator()
    package = Package(name="numpy", version="1.0.0")
    log = lambda _line: None  # noqa: E731
    cancel = CancelToken()
    service = PackageService(operator)

    service.upgrade(environment, package, "2.0.0", log, cancel)

    assert operator.calls == [("upgrade", environment, package, "2.0.0", log, cancel)]


def test_upgrade_all_delegates(tmp_path: Path) -> None:
    environment = make_environment(tmp_path)
    operator = FakeOperator()
    packages = [Package(name="numpy", version="1.0.0")]
    log = lambda _line: None  # noqa: E731
    cancel = CancelToken()
    service = PackageService(operator)

    service.upgrade_all(environment, packages, log, cancel)

    assert operator.calls == [("upgrade_all", environment, tuple(packages), log, cancel)]
