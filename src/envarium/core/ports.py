"""平台适配端口：新增平台只需实现这些协议。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Protocol

from envarium.core.cancellation import CancelToken
from envarium.core.mirror_presets import Mirror
from envarium.core.models import (
    CondaChannel,
    CondaRuntime,
    DependencyCheck,
    Environment,
    EnvironmentLibraryState,
    EnvironmentMetrics,
    Package,
    PackageSource,
    PythonToolchain,
    SystemInfo,
    TerminalKind,
)

LineSink = Callable[[str], None]


class PlatformProvider(Protocol):
    """发现并解释本机上的 Python 环境，统计环境目录占用。"""

    def discover_installations(self) -> list[Environment]:
        """枚举系统安装的 Python 解释器（含 conda 发行版）。"""
        ...

    def discover_conda_environments(self) -> list[Environment]:
        """枚举 conda 环境（含 base）。"""
        ...

    def inspect(self, path: Path) -> Environment | None:
        """把用户指定的目录识别为环境；无法识别时返回 None。"""
        ...

    def metrics_signature(self, path: Path) -> tuple[int, ...]:
        """统计缓存的轻量校验值。"""
        ...

    def directory_metrics(self, path: Path) -> EnvironmentMetrics:
        """遍历环境目录并返回占用统计。"""
        ...

    def is_orphaned(self, environment: Environment) -> bool:
        """判断环境是否已失去运行基础（例如 venv 的基础解释器不存在）。"""
        ...


class EnvironmentLibraryStore(Protocol):
    """持久化环境库的手动路径与派生缓存。"""

    def load_environment_library(self) -> EnvironmentLibraryState: ...

    def update_environment_library(
        self, transform: Callable[[EnvironmentLibraryState], EnvironmentLibraryState]
    ) -> EnvironmentLibraryState: ...


class EnvironmentOperator(Protocol):
    """对环境执行创建、变更与外部程序唤起。"""

    def create_venv(
        self,
        interpreter: Path,
        target: Path,
        *,
        system_site_packages: bool,
        cancel: CancelToken,
    ) -> Path: ...

    def create_conda(
        self, name: str, python_version: str, channel: CondaChannel, cancel: CancelToken
    ) -> Path: ...

    def list_conda_python_versions(self, channel: CondaChannel) -> list[str]: ...

    def remove(self, environment: Environment, cancel: CancelToken) -> None: ...

    def rename(self, environment: Environment, new_name: str, cancel: CancelToken) -> Path: ...

    def clone(self, environment: Environment, new_name: str, cancel: CancelToken) -> Path: ...

    def list_packages(self, environment: Environment) -> list[Package]: ...

    def install(
        self,
        environment: Environment,
        specs: Sequence[str],
        source: PackageSource,
        log: LineSink,
        cancel: CancelToken,
    ) -> None: ...

    def uninstall(
        self, environment: Environment, package: Package, log: LineSink, cancel: CancelToken
    ) -> None: ...

    def upgrade(
        self,
        environment: Environment,
        package: Package,
        version: str | None,
        log: LineSink,
        cancel: CancelToken,
    ) -> None: ...

    def upgrade_all(
        self,
        environment: Environment,
        packages: Sequence[Package],
        log: LineSink,
        cancel: CancelToken,
    ) -> None: ...

    def list_package_versions(self, environment: Environment, package: Package) -> list[str]: ...

    def check_dependencies(self, environment: Environment) -> DependencyCheck: ...

    def activation_command(self, environment: Environment, terminal: TerminalKind) -> str: ...

    def open_terminal(self, environment: Environment, terminal: TerminalKind) -> None: ...


class MirrorOperator(Protocol):
    """写入或恢复当前用户级的镜像配置。"""

    def apply(self, mirror: Mirror) -> None: ...

    def restore(self) -> None: ...

    def backup_available(self) -> bool: ...


class RuntimeProbe(Protocol):
    """探测操作系统、系统 Python 的 pip、conda 运行时。"""

    def system_info(self) -> SystemInfo: ...

    def python_toolchains(
        self, installations: Sequence[Environment]
    ) -> list[PythonToolchain]: ...

    def conda_runtime(self) -> CondaRuntime | None: ...

    def upgrade_pip(self, interpreter: Path, log: LineSink, cancel: CancelToken) -> None: ...

    def upgrade_conda(self, executable: Path, log: LineSink, cancel: CancelToken) -> None: ...

    def clean_pip_cache(self, interpreter: Path, log: LineSink, cancel: CancelToken) -> None: ...

    def clean_conda(self, executable: Path, log: LineSink, cancel: CancelToken) -> None: ...
