"""概览数据汇总：系统、Python/pip、conda、环境清单与卫生清理的唯一入口。"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path

from envarium.core.cancellation import CancelToken
from envarium.core.models import (
    DuplicatePackage,
    Environment,
    EnvKind,
    HygieneReport,
    OverviewData,
    PythonToolchain,
)
from envarium.core.naming import normalize_dist_name
from envarium.core.ports import EnvironmentOperator, LineSink, RuntimeProbe
from envarium.core.versions import sort_versions

logger = logging.getLogger(__name__)


class OverviewService:
    """对界面暴露的概览唯一入口。"""

    def __init__(self, probe: RuntimeProbe, operations: EnvironmentOperator) -> None:
        self._probe = probe
        self._operations = operations

    def snapshot(self, environments: Sequence[Environment]) -> OverviewData:
        """汇总运行时与环境信息；阻塞调用，应由后台任务执行。"""
        return OverviewData(
            system=self._probe.system_info(),
            pythons=self._probe.python_toolchains(
                [item for item in environments if item.kind is EnvKind.PYTHON]
            ),
            conda=self._probe.conda_runtime(),
            venvs=[item for item in environments if item.kind is EnvKind.VENV],
            conda_environments=[
                item for item in environments if item.kind is EnvKind.CONDA
            ],
        )

    def hygiene(
        self, environments: Sequence[Environment], cancel: CancelToken
    ) -> HygieneReport:
        """扫描全部可用环境，统计跨环境重复安装的包；阻塞调用，应由后台任务执行。"""
        counts: dict[str, int] = {}
        names: dict[str, str] = {}
        versions: dict[str, set[str]] = {}
        scanned = 0
        skipped: list[str] = []
        for environment in environments:
            if not environment.available or environment.orphaned:
                continue
            cancel.raise_if_cancelled()
            try:
                packages = self._operations.list_packages(environment)
            except Exception as error:  # noqa: BLE001
                logger.warning(
                    "读取环境包列表失败，跳过重复包统计：%s（%s）", environment.name, error
                )
                skipped.append(environment.name)
                continue
            scanned += 1
            seen: set[str] = set()
            for package in packages:
                key = normalize_dist_name(package.name)
                if not key or key in seen:
                    continue
                seen.add(key)
                counts[key] = counts.get(key, 0) + 1
                names.setdefault(key, package.name)
                if package.version:
                    versions.setdefault(key, set()).add(package.version)
        duplicates = [
            DuplicatePackage(
                name=names[key],
                environment_count=count,
                versions=sort_versions(versions.get(key, set())),
            )
            for key, count in counts.items()
            if count >= 2
        ]
        duplicates.sort(key=lambda item: (-item.environment_count, item.name.lower()))
        return HygieneReport(
            duplicate_packages=duplicates,
            scanned_environments=scanned,
            skipped_environments=skipped,
        )

    def upgrade_pip(
        self, toolchain: PythonToolchain, log: LineSink, cancel: CancelToken
    ) -> None:
        """升级系统 Python 附带的 pip；阻塞调用，应由后台任务执行。"""
        self._probe.upgrade_pip(toolchain.environment.interpreter, log, cancel)

    def upgrade_conda(self, executable: Path, log: LineSink, cancel: CancelToken) -> None:
        """升级 base 环境中的 conda；阻塞调用，应由后台任务执行。"""
        self._probe.upgrade_conda(executable, log, cancel)

    def clean_pip_cache(self, interpreter: Path, log: LineSink, cancel: CancelToken) -> None:
        self._probe.clean_pip_cache(interpreter, log, cancel)

    def clean_conda(self, executable: Path, log: LineSink, cancel: CancelToken) -> None:
        self._probe.clean_conda(executable, log, cancel)
