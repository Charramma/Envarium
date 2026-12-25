"""领域模型：整个应用对「Python 环境」的唯一定义源。"""

from __future__ import annotations

import os
from collections.abc import Iterable
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class EnvKind(StrEnum):
    """环境类型。"""

    PYTHON = "python"
    CONDA = "conda"
    VENV = "venv"


class CondaChannel(StrEnum):
    """创建 conda 环境时可选的频道。"""

    DEFAULTS = "defaults"
    CONDA_FORGE = "conda-forge"


class TerminalKind(StrEnum):
    """可唤起的外部终端。"""

    POWERSHELL = "powershell"
    CMD = "cmd"
    WINDOWS_TERMINAL = "windows_terminal"


class ExportFormat(StrEnum):
    """环境信息的导出格式。"""

    REQUIREMENTS = "requirements"
    CONDA_ENV = "conda_env"
    JSON = "json"

    @property
    def file_name(self) -> str:
        return {
            ExportFormat.REQUIREMENTS: "requirements.txt",
            ExportFormat.CONDA_ENV: "environment.yml",
            ExportFormat.JSON: "environment.json",
        }[self]


def normalize_path(path: Path) -> str:
    """路径比较与去重的规范形式（Windows 下大小写不敏感）。"""
    return os.path.normcase(os.path.abspath(path))


class Environment(BaseModel):
    """一个可用的 Python 环境。"""

    model_config = ConfigDict(frozen=True)

    name: str
    path: Path
    kind: EnvKind
    version: str
    interpreter: Path
    is_base: bool = False
    available: bool = True
    orphaned: bool = False
    on_path: bool = False

    @property
    def key(self) -> str:
        return normalize_path(self.path)

    @property
    def removable(self) -> bool:
        """系统安装解释器与 conda base 不可重建，不提供删除。"""
        return self.kind is not EnvKind.PYTHON and not self.is_base

    @property
    def renamable(self) -> bool:
        return self.removable

    @property
    def cloneable(self) -> bool:
        return self.kind is EnvKind.CONDA and not self.is_base


class PackageSource(StrEnum):
    """包来源：conda 频道安装，或 pip 从 PyPI 安装。"""

    CONDA = "conda"
    PYPI = "pypi"


class Package(BaseModel):
    """环境中的一个已安装包。"""

    model_config = ConfigDict(frozen=True)

    name: str
    version: str
    source: PackageSource = PackageSource.CONDA
    size_bytes: int | None = None
    size_from_archive: bool = False


class DependencyCheck(BaseModel):
    """pip check 的结果：冲突明细，或检查本身不可用的原因。"""

    model_config = ConfigDict(frozen=True)

    issues: list[str] = Field(default_factory=list)
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.issues and not self.error


class PackageSnapshot(BaseModel):
    """包管理页一次读取的全部内容：已安装包与依赖一致性。"""

    model_config = ConfigDict(frozen=True)

    packages: list[Package] = Field(default_factory=list)
    dependency_check: DependencyCheck = Field(default_factory=DependencyCheck)


class DuplicatePackage(BaseModel):
    """在多个环境中重复安装的包。"""

    model_config = ConfigDict(frozen=True)

    name: str
    environment_count: int
    versions: list[str] = Field(default_factory=list)


class HygieneReport(BaseModel):
    """跨环境包扫描结果：重复包统计与扫描覆盖情况。"""

    model_config = ConfigDict(frozen=True)

    duplicate_packages: list[DuplicatePackage] = Field(default_factory=list)
    scanned_environments: int = 0
    skipped_environments: list[str] = Field(default_factory=list)


class EnvironmentMetrics(BaseModel):
    """环境目录的占用空间、最近修改时间与可写性。"""

    model_config = ConfigDict(frozen=True)

    size_bytes: int
    modified_at: datetime
    writable: bool


class MetricsCacheEntry(BaseModel):
    """环境统计的持久化缓存：内容校验签名与统计结果。"""

    model_config = ConfigDict(frozen=True)

    signature: tuple[int, ...]
    metrics: EnvironmentMetrics


class EnvironmentLibraryState(BaseModel):
    """环境库持久化状态：手动路径与可丢弃的派生缓存。"""

    manual_paths: list[Path] = Field(default_factory=list)
    environments: dict[str, Environment] = Field(default_factory=dict)
    metrics: dict[str, MetricsCacheEntry] = Field(default_factory=dict)


class PackageDiff(BaseModel):
    """同一包在两个环境中的版本差异。"""

    model_config = ConfigDict(frozen=True)

    name: str
    left_version: str = ""
    right_version: str = ""

    @property
    def differs(self) -> bool:
        return self.left_version != self.right_version


class SystemInfo(BaseModel):
    """操作系统标识。"""

    model_config = ConfigDict(frozen=True)

    name: str
    release: str
    version: str
    machine: str
    display: str


class PythonToolchain(BaseModel):
    """系统安装的 Python 及其附带的 pip。"""

    model_config = ConfigDict(frozen=True)

    environment: Environment
    pip_version: str = ""
    pip_path: Path | None = None
    externally_managed: bool = False


class CondaRuntime(BaseModel):
    """conda 可执行文件与版本。"""

    model_config = ConfigDict(frozen=True)

    executable: Path
    version: str


class OverviewData(BaseModel):
    """概览页一次性展示的运行时信息。"""

    model_config = ConfigDict(frozen=True)

    system: SystemInfo
    pythons: list[PythonToolchain]
    conda: CondaRuntime | None
    venvs: list[Environment]
    conda_environments: list[Environment]


def dedupe_environments(environments: Iterable[Environment]) -> list[Environment]:
    """按环境路径去重，同一路径保留首次出现的记录。"""
    unique: dict[str, Environment] = {}
    for environment in environments:
        unique.setdefault(environment.key, environment)
    return list(unique.values())
